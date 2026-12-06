"""Phase 6 gauges on /metrics: online-store freshness verdict and DB pool capacity."""

from __future__ import annotations

import re
import time

import pytest

from riskstream.api.routes.health import FRESHNESS_REASONS
from riskstream.config import StreamingConfig
from riskstream.features.online_store import FeatureStoreError


def _sample(text: str, name: str, labels: str = "") -> float | None:
    m = re.search(rf"^{re.escape(name)}{re.escape(labels)} (\S+)$", text, re.M)
    return float(m.group(1)) if m else None


class MetaStore:
    def __init__(self, meta=None, down=False):
        self.meta, self.down = meta or {}, down

    def read_meta(self):
        if self.down:
            raise FeatureStoreError("down") from ConnectionError()
        return self.meta


def _healthy_meta(cfg) -> dict:
    now = str(int(time.time() * 1000))
    return {"bootstrap_completed_at_ms": now, "layout": cfg.namespace, "relay_heartbeat_ms": now,
            "consumer_heartbeat_ms": now, "consumer_state": "running"}


def _active(text: str) -> list[str]:
    return [r for r in FRESHNESS_REASONS
            if _sample(text, "riskstream_online_store_state", f'{{reason="{r}"}}') == 1.0]


@pytest.mark.parametrize("case", ["ok", "not_bootstrapped", "consumer_heartbeat_stale", "redis_unavailable"])
def test_online_store_gauges_follow_freshness_verdict(make_client, case):
    cfg = StreamingConfig.load(serving_feature_source="redis")
    meta = _healthy_meta(cfg)
    store = {
        "ok": MetaStore(meta),
        "not_bootstrapped": MetaStore({}),
        "consumer_heartbeat_stale": MetaStore({**meta, "consumer_heartbeat_ms": "1"}),
        "redis_unavailable": MetaStore(down=True),
    }[case]
    text = make_client(stream_cfg=cfg, feature_store=store).get("/metrics").text
    assert _sample(text, "riskstream_online_store_usable") == (1.0 if case == "ok" else 0.0)
    assert _active(text) == [case]  # exactly one reason is active; the rest are 0


def test_online_store_check_error_counted(make_client):
    cfg = StreamingConfig.load(serving_feature_source="redis")
    c = make_client(stream_cfg=cfg, feature_store=MetaStore(down=True))
    before = _sample(c.get("/metrics").text, "riskstream_online_store_check_errors_total")
    after = _sample(c.get("/metrics").text, "riskstream_online_store_check_errors_total")
    assert before is not None and after == before + 1


def test_online_store_gauges_switch_back_when_store_recovers(make_client):
    cfg = StreamingConfig.load(serving_feature_source="redis")
    store = MetaStore(down=True)
    c = make_client(stream_cfg=cfg, feature_store=store)
    assert _active(c.get("/metrics").text) == ["redis_unavailable"]
    store.down, store.meta = False, _healthy_meta(cfg)
    text = c.get("/metrics").text
    assert _active(text) == ["ok"] and _sample(text, "riskstream_online_store_usable") == 1.0


def test_not_configured_when_redis_url_missing(make_client):
    text = make_client(stream_cfg=StreamingConfig.load(serving_feature_source="redis")).get("/metrics").text
    assert _active(text) == ["not_configured"]


def test_db_pool_gauges(client):
    text = client.get("/metrics").text
    cap = _sample(text, "riskstream_db_pool_capacity")
    size = _sample(text, "riskstream_db_pool_size")
    assert cap is not None and size is not None and cap >= size


# ------------------------------------------------------------------ review queue limit gauge

def test_review_queue_limit_gauge_follows_the_loaded_policy(artifacts, db_url, tmp_path):
    import json

    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine

    from riskstream.api.main import create_app
    from riskstream.config import AppConfig, StreamingConfig
    from tests.api.conftest import make_settings

    def metrics_text(extra: dict) -> str:
        data = json.loads(artifacts["policy"].read_text()) | extra
        path = tmp_path / f"policy_{len(extra)}.json"
        path.write_text(json.dumps(data))
        settings = make_settings({**artifacts, "policy": path}, db_url)
        engine = create_engine(db_url, connect_args={"check_same_thread": False})
        app = create_app(settings, AppConfig.load(), engine=engine,
                         stream_cfg=StreamingConfig.load(serving_feature_source="postgres"))
        with TestClient(app, raise_server_exceptions=False) as client:
            text = client.get("/metrics").text
        engine.dispose()
        return text

    with_limit = metrics_text({"max_review_rate": 0.03})
    assert _sample(with_limit, "riskstream_review_queue_limit_ratio", '{policy_version="test-1"}') == 0.03
    # A policy that states no limit must REMOVE the series (a stale value from the previous policy would
    # make the alert compare against the wrong limit); the alert then has nothing to compare with.
    without_limit = metrics_text({})
    assert "riskstream_review_queue_limit_ratio{" not in without_limit
    assert "# TYPE riskstream_review_queue_limit_ratio gauge" in without_limit
