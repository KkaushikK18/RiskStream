"""PostgreSQL integration tests. Run with a disposable database:

    $env:RISKSTREAM_TEST_DATABASE_URL = "postgresql+psycopg://riskstream:...@localhost:5433/riskstream_test"
    python -m pytest tests/integration -q

The tests drop and recreate every RiskStream table in that database.
"""

from __future__ import annotations

import concurrent.futures
import os
import threading

import pytest

URL = os.environ.get("RISKSTREAM_TEST_DATABASE_URL")
pytestmark = [pytest.mark.postgres, pytest.mark.skipif(not URL, reason="RISKSTREAM_TEST_DATABASE_URL not set")]


@pytest.fixture
def pg_engine():
    from sqlalchemy import create_engine, text

    from riskstream.storage.admin import alembic_config, upgrade

    engine = create_engine(URL)
    from alembic import command

    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        for t in ("case_events", "console_sessions", "console_items", "console_events", "console_jobs",
                  "ieee_outcomes", "ieee_clocks", "ieee_replay_scores", "audit_events", "outbox_events", "model_evaluations", "model_deployments", "labels",
                  "predictions", "transactions"):
            conn.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
    upgrade(URL)
    yield engine
    command.downgrade(alembic_config(URL), "base")
    engine.dispose()


def test_ieee_concurrent_insert(pg_engine):
    from decimal import Decimal

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from riskstream.storage.models import IEEEReplayRow, OutboxEventRow
    from riskstream.storage.repositories import ieee_replay

    fields = {"amount": 12.345678, "event_time_s": 86401}
    result = dict(scenario_id="demo", transaction_id="source", model_version="m", policy_version="p",
                  feature_version="f", fraud_probability=0.5, decision="REVIEW", scored_at="2026-01-01T00:00:00Z")
    barrier = threading.Barrier(4)

    def insert(_):
        with Session(pg_engine) as session, session.begin():
            barrier.wait(timeout=10)
            return ieee_replay.store(session, fields=fields, features={"M1": float("nan")}, result=result,
                                     digest=ieee_replay.fingerprint(fields), actor="test")

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(insert, range(4))) == 1
    with Session(pg_engine) as session:
        row = session.scalars(select(IEEEReplayRow)).one()
        assert row.amount == Decimal("12.345678") and row.features == {"M1": None}
        event = session.scalars(select(OutboxEventRow)).one()
        assert event.topic == "ieee_cis.scored.v1"
        assert event.payload["source_transaction_id"] == "source"


def test_schema_matches_models(pg_engine):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from riskstream.storage.models import Base

    with pg_engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []


def test_copy_backfill_and_sql_parity(pg_engine, small_canonical):
    import math

    import polars as pl

    from riskstream.features.derive import primitive_columns
    from riskstream.features.offline import compute_primitives
    from riskstream.storage.admin import seed_history
    from riskstream.storage.database import session_factory
    from riskstream.storage.repositories.feature_history import history_primitives

    first = seed_history(pg_engine, "synthetic", canonical=small_canonical)
    again = seed_history(pg_engine, "synthetic", canonical=small_canonical)
    assert first["rows_inserted"] == small_canonical.select(pl.len()).collect().item()
    assert again["rows_inserted"] == 0
    offline = compute_primitives(small_canonical, (24, 168)).collect().sample(300, seed=3)
    with session_factory(pg_engine)() as s:
        for row in offline.iter_rows(named=True):
            got = history_primitives(s, row["dest_id"], row["orig_id"], row["step"], (24, 168))
            for col in primitive_columns((24, 168)):
                want = row[col]
                if want is None or (isinstance(want, float) and math.isnan(want)):
                    assert got[col] is None
                else:
                    assert got[col] == pytest.approx(want, rel=1e-9, abs=1e-6)


def test_concurrent_duplicate_scores_store_one_prediction(pg_engine, artifacts):
    """Real race on PostgreSQL: 8 threads submit the same transaction at once."""
    from sqlalchemy import func, select

    from riskstream.api.schemas.scoring import ScoreRequest
    from riskstream.config import AppConfig
    from riskstream.features.registry import get_registry
    from riskstream.inference.model_loader import load_serving_model
    from riskstream.inference.predictor import ScoringService
    from riskstream.storage.database import create_db_engine, session_factory
    from riskstream.storage.models import PredictionRow
    from tests.conftest import txn

    cfg = AppConfig.load()
    engine = create_db_engine(URL, cfg)
    model = load_serving_model(artifacts["bundle"], artifacts["policy"], get_registry(), False)
    service = ScoringService(session_factory(engine), model, get_registry(), cfg, "it")
    barrier = threading.Barrier(8)

    def go(_):
        barrier.wait()
        return service.score(ScoreRequest(**txn("race-1")), "it")

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        results = list(pool.map(go, range(8)))
    assert sum(not r.idempotent_replay for r in results) == 1
    assert len({r.fraud_probability for r in results}) == 1
    with session_factory(engine)() as s:
        assert s.execute(select(func.count()).select_from(PredictionRow)).scalar_one() == 1
    engine.dispose()


def test_serving_parity_rolls_back_and_is_repeatable(pg_engine, small_canonical, artifacts):
    """Rolled-back parity: features match offline, the database is unchanged, and a
    second run on the same steps works."""
    import polars as pl
    from sqlalchemy import func, select

    from riskstream.config import AppConfig
    from riskstream.features.offline import build_feature_frame
    from riskstream.features.registry import get_registry
    from riskstream.inference.model_loader import load_serving_model
    from riskstream.inference.predictor import ScoringService
    from riskstream.inference.serving_parity import check_serving_parity
    from riskstream.storage.admin import seed_history
    from riskstream.storage.database import create_db_engine
    from riskstream.storage.models import OutboxEventRow, PredictionRow, TransactionRow

    registry, cfg = get_registry(), AppConfig.load()
    seed_history(pg_engine, "synthetic", canonical=small_canonical, until_step=30)
    offline = build_feature_frame(small_canonical, registry).collect()
    engine = create_db_engine(URL, cfg)
    model = load_serving_model(artifacts["bundle"], artifacts["policy"], registry, False)

    def counts():
        from sqlalchemy.orm import Session

        with Session(pg_engine) as s:
            return tuple(s.execute(select(func.count()).select_from(m)).scalar_one()
                         for m in (TransactionRow, PredictionRow, OutboxEventRow))

    before = counts()
    runs = [check_serving_parity(engine, model, lambda ss: ScoringService(ss, model, registry, cfg, "p"),
                                 "synthetic", None, 3, canonical=small_canonical,
                                 offline_rows=lambda ids: offline.filter(pl.col("transaction_id").is_in(ids)))
            for _ in range(2)]
    engine.dispose()
    for r in runs:
        assert r["start_step"] == 31 and r["mode"] == "rolled_back"
        assert r["rows_scored"] > 0 and r["feature_mismatches"] == 0
        assert r["decisions_identical"] == r["rows_scored"]
    assert counts() == before


def test_statement_timeout_is_applied(pg_engine):
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    from riskstream.config import AppConfig
    from riskstream.storage.database import create_db_engine

    engine = create_db_engine(URL, AppConfig.load(db_statement_timeout_ms=200))
    with pytest.raises(OperationalError), engine.connect() as conn:
        conn.execute(text("SELECT pg_sleep(2)"))
    engine.dispose()
