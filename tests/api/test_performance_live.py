"""The live performance input: labels read from the database are known by ``label_time``, never ``available_at``."""

from __future__ import annotations

from datetime import UTC, timedelta

import polars as pl
import pytest
from sqlalchemy.orm import Session

from riskstream.labels import sender
from riskstream.models.evaluation import CostMatrix
from riskstream.monitoring.performance import weekly_report
from riskstream.monitoring.performance_sources import live_frame
from riskstream.storage.models import LabelRow
from tests.api.conftest import EPOCH
from tests.api.test_label_sender import Scenario, _score_many, labeler_client


@pytest.fixture
def sc(client, db_url):
    s = Scenario(client, db_url)
    yield s
    s.engine.dispose()


def _frame(sc, ids, as_of_step=10_000):
    truth = sc.truth(set(ids), ids)                               # everything is fraud: the strongest case
    sender.run("paysim", sessions=sc.sessions, truth=truth, client=labeler_client(sc.client), epoch=EPOCH,
               as_of_step=as_of_step)
    with Session(sc.engine) as s:
        return live_frame(s, truth)


def test_live_frame_carries_label_time_and_null_labels_for_unlabelled_payments(sc):
    ids = _score_many(sc, 60)
    frame, no_truth = _frame(sc, ids)
    assert len(frame) == 60 and no_truth == 0
    declined = frame.filter(pl.col("decision") == "DECLINE")
    assert declined["label_time"].null_count() == len(declined) and declined["label_is_fraud"].null_count() == len(declined)
    labelled = frame.filter(pl.col("label_time").is_not_null())
    assert 0 < len(labelled) == len(frame) - len(declined)         # all fraud: approvals get chargebacks, reviews get labels
    assert labelled["label_is_fraud"].all()
    assert frame["event_time"].dtype == pl.Datetime("us", "UTC") and frame["amount"].dtype == pl.Float64


def test_a_label_is_known_by_label_time_even_though_available_at_is_long_past(sc):
    ids = _score_many(sc, 60)
    frame, _ = _frame(sc, ids)
    with Session(sc.engine) as s:
        received = [r.available_at.replace(tzinfo=UTC) for r in s.query(LabelRow)]
    cm = CostMatrix.from_config(dataset="paysim")
    labelled = frame.filter(pl.col("label_time").is_not_null())["label_time"].sort()
    as_of = labelled[len(labelled) // 2]                           # half of the labels are known by then
    assert all(a > as_of + timedelta(days=30) for a in received)   # every label was "received" long after as_of
    rep = weekly_report(frame, epoch=EPOCH, as_of=as_of, maturity=timedelta(0), cost_matrix=cm, review_limit=0.03,
                        min_matured=1)["overall"]
    expected = frame.filter(pl.col("label_time") <= as_of).filter(pl.col("event_time") <= as_of)
    assert rep["known_fraud"] == len(expected.filter(pl.col("decision") != "DECLINE")) > 0
    assert rep["known_fraud"] < len(labelled)                      # using available_at would count all of them


def test_unmatured_payments_are_excluded_end_to_end(sc):
    ids = _score_many(sc, 60)
    frame, _ = _frame(sc, ids)
    cm = CostMatrix.from_config(dataset="paysim")
    as_of, maturity = EPOCH + timedelta(hours=3), timedelta(hours=2)
    rep = weekly_report(frame, epoch=EPOCH, as_of=as_of, maturity=maturity, cost_matrix=cm, review_limit=None,
                        min_matured=1)["overall"]
    expect = int((frame["event_time"] + maturity <= as_of).sum())
    assert rep["matured"] == expect and 0 < expect < 60 and rep["unmatured_excluded"] == 60 - expect
