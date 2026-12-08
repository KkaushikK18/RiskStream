"""Delivering simulated labels through POST /v1/labels, against the real API and a migrated test database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import polars as pl
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from riskstream.labels import sender
from riskstream.labels.process import LabelConfig, plan_labels
from riskstream.storage.models import AuditEventRow, LabelRow, OutboxEventRow
from tests.api.conftest import EPOCH, auth, ts, txn

PAYSIM = LabelConfig.load("paysim")


class Scenario:
    """Scores a few payments, with decisions we control, and exposes the sender's inputs."""

    def __init__(self, client, db_url):
        self.client, self.db_url = client, db_url
        self.engine = create_engine(db_url)
        self.sessions = sessionmaker(self.engine)

    def score(self, tid: str, amount: float, step: int = 1) -> dict:
        r = self.client.post("/v1/score", json=txn(transaction_id=tid, amount=amount, timestamp=ts(step)), headers=auth())
        assert r.status_code == 201, r.text
        return r.json()

    def truth(self, frauds: set[str], ids: list[str]) -> pl.DataFrame:
        return pl.DataFrame({"transaction_id": ids, "is_fraud": [i in frauds for i in ids]})


@pytest.fixture
def sc(client, db_url):
    s = Scenario(client, db_url)
    yield s
    s.engine.dispose()


def labeler_client(client, role: str = "labeler") -> httpx.Client:
    """The TestClient is an httpx.Client; give it the labeler key by default."""
    client.headers.update(auth(role))
    return client


def count(sc, model) -> int:
    with Session(sc.engine) as s:
        return s.execute(select(func.count()).select_from(model)).scalar()


def _score_many(sc, n: int = 60) -> list[str]:
    ids = []
    for i in range(n):
        tid = f"lab_{i:04d}"
        sc.score(tid, amount=10.0 + i * 25, step=1 + i // 20)
        ids.append(tid)
    return ids


# ------------------------------------------------------------------ reading what to label

def test_read_decisions_returns_champion_decisions_with_steps(sc):
    ids = _score_many(sc, 30)
    with Session(sc.engine) as s:
        d = sender.read_decisions(s)
        assert sorted(d["transaction_id"].to_list()) == sorted(ids)
        assert set(d["decision"]) <= {"APPROVE", "REVIEW", "DECLINE"}
        assert d["event_time"].dtype == pl.Datetime("us", "UTC")
        only_step_2 = sender.read_decisions(s, from_step=2, to_step=2)
        assert set(only_step_2["step"]) == {2} and 0 < len(only_step_2) < len(d)
        assert sender.latest_stored_step(s) == 2


def test_as_of_time_is_the_end_of_the_step():
    assert sender.as_of_time(EPOCH, 1) == EPOCH + timedelta(hours=1)
    assert sender.as_of_time(EPOCH, 24) == EPOCH + timedelta(days=1)


def test_payments_without_ground_truth_are_dropped_and_counted():
    dec = pl.DataFrame({"transaction_id": ["a", "b", "c"], "decision": ["APPROVE"] * 3})
    truth = pl.DataFrame({"transaction_id": ["a", "c"], "is_fraud": [True, False]})
    known, missing = sender.attach_truth(dec, truth)
    assert known["transaction_id"].to_list() == ["a", "c"] and missing == 1


# ------------------------------------------------------------------ delivery end to end

def test_labels_are_stored_with_label_time_source_outbox_and_audit(sc):
    ids = _score_many(sc, 60)
    frauds = set(ids[::3])
    client = labeler_client(sc.client)
    report = sender.run("paysim", sessions=sc.sessions, truth=sc.truth(frauds, ids), client=client, epoch=EPOCH,
                        as_of_step=10_000)                       # far future: everything is known
    d = report["delivery"]
    assert report["no_ground_truth"] == 0 and d["attempted"] == d["created"] > 0
    assert d["replayed"] == d["conflict"] == d["error"] == d["not_found"] == d["rejected"] == 0
    assert count(sc, LabelRow) == d["created"]
    assert count(sc, OutboxEventRow) >= d["created"]
    with Session(sc.engine) as s:
        assert s.execute(select(func.count()).select_from(AuditEventRow).where(
            AuditEventRow.event_type == "label_recorded")).scalar() == d["created"]
        rows = s.execute(select(LabelRow)).scalars().all()
        assert {r.source for r in rows} <= {"chargeback", "analyst_review"}
        assert all(r.submitted_by == "labeler-svc" for r in rows)   # attributed to the key actually used
        # label_time is the simulated "known at" time: after the transaction, in the simulated past
        for r in rows:
            assert r.label_time.replace(tzinfo=UTC) > EPOCH
            assert r.label_time.replace(tzinfo=UTC) < datetime.now(UTC)


def test_only_fraud_the_system_could_have_seen_is_labelled(sc):
    """Declined payments and legitimate approvals never receive a label; the rule is applied end to end."""
    ids = _score_many(sc, 60)
    with Session(sc.engine) as s:
        decisions = sender.read_decisions(s)
    truth = sc.truth(set(ids), ids)                               # everything is fraud: the strongest case
    labelled = plan_labels(decisions.join(truth, on="transaction_id"), PAYSIM)
    declined = set(decisions.filter(pl.col("decision") == "DECLINE")["transaction_id"])
    sender.run("paysim", sessions=sc.sessions, truth=truth, client=labeler_client(sc.client), epoch=EPOCH,
               as_of_step=10_000)
    with Session(sc.engine) as s:
        stored = {r.transaction_id for r in s.execute(select(LabelRow)).scalars()}
    assert stored == set(labelled.filter(pl.col("label_time").is_not_null())["transaction_id"])
    assert not (stored & declined)


def test_resending_is_idempotent(sc):
    ids = _score_many(sc, 40)
    kwargs = dict(sessions=sc.sessions, truth=sc.truth(set(ids[::2]), ids), client=labeler_client(sc.client),
                  epoch=EPOCH, as_of_step=10_000)
    first = sender.run("paysim", **kwargs)["delivery"]
    n_labels, n_outbox = count(sc, LabelRow), count(sc, OutboxEventRow)
    second = sender.run("paysim", **kwargs)["delivery"]
    assert second["created"] == 0 and second["replayed"] == first["created"]
    assert second["conflict"] == second["error"] == 0
    assert count(sc, LabelRow) == n_labels and count(sc, OutboxEventRow) == n_outbox   # nothing duplicated


def test_labels_arrive_in_stages_as_simulated_time_advances(sc):
    ids = _score_many(sc, 60)
    truth = sc.truth(set(ids), ids)
    kw = dict(sessions=sc.sessions, truth=truth, client=labeler_client(sc.client), epoch=EPOCH)
    early = sender.run("paysim", as_of_step=3, **kw)["delivery"]            # 3 hours after the epoch
    stored_early = count(sc, LabelRow)
    mid = sender.run("paysim", as_of_step=40, **kw)["delivery"]
    stored_mid = count(sc, LabelRow)
    late = sender.run("paysim", as_of_step=10_000, **kw)["delivery"]
    stored_late = count(sc, LabelRow)
    assert stored_early == early["created"] and stored_mid == stored_early + mid["created"]
    assert stored_late == stored_mid + late["created"]
    assert stored_early < stored_mid < stored_late
    assert mid["replayed"] == early["created"] and late["replayed"] == stored_mid       # earlier ones were not resent as new


def test_dry_run_sends_nothing_and_needs_no_client(sc):
    ids = _score_many(sc, 30)
    report = sender.run("paysim", sessions=sc.sessions, truth=sc.truth(set(ids), ids), client=None, epoch=EPOCH,
                        as_of_step=10_000, dry_run=True)
    assert report["dry_run"] and "delivery" not in report and report["plan"]["labelled_eventually"] > 0
    assert count(sc, LabelRow) == 0
    with Session(sc.engine) as s:                                 # and no label event was queued either
        assert s.execute(select(func.count()).select_from(OutboxEventRow).where(
            OutboxEventRow.topic == "transactions.labeled")).scalar() == 0
    assert report["decisions"] and sum(report["decisions"].values()) == report["payments_scored"]


def test_nothing_scored_is_not_an_error(sc):
    report = sender.run("paysim", sessions=sc.sessions, truth=pl.DataFrame({"transaction_id": [], "is_fraud": []},
                                                                           schema={"transaction_id": pl.String,
                                                                                   "is_fraud": pl.Boolean}),
                        client=None, epoch=EPOCH, dry_run=True)
    assert report["payments_scored"] == 0 and "no API-scored payments" in report["note"]


def test_a_client_is_required_unless_dry_run(sc):
    ids = _score_many(sc, 10)
    with pytest.raises(ValueError, match="client"):
        sender.run("paysim", sessions=sc.sessions, truth=sc.truth(set(ids), ids), client=None, epoch=EPOCH,
                   as_of_step=10_000)


# ------------------------------------------------------------------ the API's own safeguards still apply

def test_a_conflicting_label_is_reported_and_never_overwrites(sc):
    ids = _score_many(sc, 60)
    client = labeler_client(sc.client)
    truth = sc.truth(set(ids), ids)
    sender.run("paysim", sessions=sc.sessions, truth=truth, client=client, epoch=EPOCH, as_of_step=10_000)
    with Session(sc.engine) as s:
        victim = s.execute(select(LabelRow).limit(1)).scalar_one()
        original = (victim.transaction_id, victim.is_fraud, victim.source)
    wrong = {"transaction_id": original[0], "is_fraud": not original[1], "source": original[2],
             "label_time": (EPOCH + timedelta(days=2)).isoformat()}
    outcome, code = sender.post_label(client, wrong)
    assert (outcome, code) == ("conflict", "label_conflict")
    with Session(sc.engine) as s:
        again = s.execute(select(LabelRow).where(LabelRow.transaction_id == original[0])).scalar_one()
        assert (again.transaction_id, again.is_fraud, again.source) == original


def test_unknown_transaction_and_bad_times_are_classified(sc):
    client = labeler_client(sc.client)
    base = {"transaction_id": "nope", "is_fraud": True, "source": "chargeback",
            "label_time": (EPOCH + timedelta(days=1)).isoformat()}
    assert sender.post_label(client, base) == ("not_found", "transaction_not_found")
    sc.score("known", 100.0, step=5)
    early = {**base, "transaction_id": "known", "label_time": EPOCH.isoformat()}          # before the payment
    assert sender.post_label(client, early) == ("rejected", "label_before_transaction")
    future = {**base, "transaction_id": "known", "label_time": (datetime.now(UTC) + timedelta(days=3)).isoformat()}
    assert sender.post_label(client, future) == ("rejected", "label_in_future")


def test_a_key_without_the_labeler_role_cannot_send(sc):
    ids = _score_many(sc, 20)
    sc.client.headers.update(auth("scorer"))
    report = sender.run("paysim", sessions=sc.sessions, truth=sc.truth(set(ids), ids), client=sc.client, epoch=EPOCH,
                        as_of_step=10_000)
    d = report["delivery"]
    assert d["created"] == 0 and d["error"] == d["attempted"] > 0 and d["error_codes"]
    assert count(sc, LabelRow) == 0


class FakeClient:
    """Scripted responses: transient 429 / 503, then success."""

    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), 0

    def post(self, url, json):
        self.calls += 1
        status = self.statuses.pop(0) if self.statuses else 201
        return httpx.Response(status, json={"error": {"code": f"code_{status}"}}, headers={"Retry-After": "1"})


def test_transient_errors_are_retried_with_backoff_then_succeed():
    slept = []
    c = FakeClient([429, 503, 201])
    assert sender.post_label(c, {}, sleep=slept.append) == ("created", None)
    assert c.calls == 3 and slept == [1.0, 1.0]


def test_transient_errors_give_up_after_the_limit():
    c = FakeClient([503] * 10)
    outcome, code = sender.post_label(c, {}, sleep=lambda s: None)
    assert outcome == "error" and c.calls == sender.MAX_ATTEMPTS and code == "code_503"
