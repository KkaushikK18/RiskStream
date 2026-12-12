"""Configuration management.

Two sources of configuration, each with one job:

* Environment variables (``.env``) hold deployment-level and secret settings:
  log level, database URLs, API key hashes, model artifact paths.
* YAML files in ``configs/`` hold versioned, reviewable settings: dataset
  paths, split boundaries, features, models, service limits.

All relative paths are resolved against the project root, so commands behave
the same regardless of the current working directory.
"""

from __future__ import annotations

import copy
import os
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache, lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
CONFIG_DIR: Path = PROJECT_ROOT / "configs"


class ApiKeyEntry(BaseModel):
    """One API client. Only the SHA-256 of the key is configured, never the key."""

    name: str = Field(pattern=r"^[A-Za-z0-9_.\-]{1,64}$")
    roles: list[str]
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    rate_per_second: float | None = Field(default=None, gt=0)


def _default_instance_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


class Settings(BaseSettings):
    """Environment-level settings. Field names map to upper-case env vars."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: str = "development"
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"
    random_seed: int = 42
    mlflow_tracking_uri: str = f"sqlite:///{(PROJECT_ROOT / 'mlflow.db').as_posix()}"

    # Serving (Phase 3)
    database_url: str | None = None
    # Owner role used for migrations and bulk loads; falls back to database_url.
    migration_database_url: str | None = None
    model_bundle_path: Path | None = None
    policy_path: Path | None = None
    ieee_model_bundle_path: str | None = None
    ieee_policy_path: str | None = None
    ieee_features_path: str | None = None
    rollout_candidates: dict[str, dict[str, str]] = {}
    # JSON list of ApiKeyEntry objects.
    api_keys: list[ApiKeyEntry] = Field(default_factory=list)
    instance_id: str = Field(default_factory=_default_instance_id)

    # Streaming and online features (Phase 4)
    redis_url: str | None = None
    kafka_bootstrap_servers: str | None = None
    # Key used by the scoring worker to call the API (a key with the scorer role).
    worker_api_key: str | None = None
    # Key with the labeler role, used by `send-labels` to deliver simulated delayed labels (Phase 7).
    labeler_api_key: str | None = None
    api_base_url: str = "http://127.0.0.1:8000"
    # Interface for worker /metrics servers: 127.0.0.1 on a laptop, 0.0.0.0 in a container
    # (only reachable on the Compose network; the ports are not published).
    metrics_host: str = "127.0.0.1"

    @property
    def admin_database_url(self) -> str | None:
        return self.migration_database_url or self.database_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached environment settings."""
    return Settings()


def resolve_path(path: str | Path) -> Path:
    """Resolve a config path against the project root unless already absolute."""
    path = Path(path)
    return path if path.is_absolute() else PROJECT_ROOT / path


@cache
def _load_yaml(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_config(name: str) -> dict[str, Any]:
    """Load ``configs/<name>.yaml``.

    Returns a fresh copy so callers can mutate it without affecting the cache.
    """
    path = CONFIG_DIR / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    return copy.deepcopy(_load_yaml(path))


def thresholds_config(dataset: str | None = None) -> dict[str, Any]:
    """``configs/thresholds.yaml``, with keys replaced by ``configs/thresholds_<dataset>.yaml``
    when that file exists.

    Costs are business assumptions that differ by domain (PaySim money transfers vs card
    e-commerce), so a dataset can carry its own cost matrix, review capacity and sensitivity
    scenarios. Replacement is per top-level key: a dataset file must give a complete
    ``cost_matrix``, ``policy`` and ``sensitivity``.
    """
    cfg = load_config("thresholds")
    if dataset and (CONFIG_DIR / f"thresholds_{dataset}.yaml").exists():
        cfg |= load_config(f"thresholds_{dataset}")
    return cfg


def dataset_config(dataset: str) -> dict[str, Any]:
    """Return the ``configs/data.yaml`` section for one dataset."""
    data_cfg = load_config("data")
    datasets = data_cfg.get("datasets", {})
    if dataset not in datasets:
        raise ValueError(f"Unknown dataset '{dataset}'. Known: {sorted(datasets)}")
    return datasets[dataset]


@dataclass(frozen=True)
class AppConfig:
    """Service limits from ``configs/app.yaml``."""

    max_body_bytes: int
    max_inflight_requests: int
    worker_threads: int
    rate_limit_per_second: float
    rate_limit_burst: int
    page_size_default: int
    page_size_max: int
    db_pool_size: int
    db_max_overflow: int
    db_pool_timeout_s: float
    db_statement_timeout_ms: int
    db_lock_timeout_ms: int
    db_connect_timeout_s: int
    simulation_epoch: datetime
    require_approved_policy: bool

    @classmethod
    def load(cls, **overrides: Any) -> AppConfig:
        c = load_config("app")
        epoch = datetime.fromisoformat(c["simulation"]["epoch"].replace("Z", "+00:00"))
        if epoch.tzinfo is None:
            raise ValueError("simulation.epoch must include a timezone")
        values = dict(
            max_body_bytes=int(c["api"]["max_body_bytes"]),
            max_inflight_requests=int(c["api"]["max_inflight_requests"]),
            worker_threads=int(c["api"]["worker_threads"]),
            rate_limit_per_second=float(c["api"]["rate_limit"]["per_second"]),
            rate_limit_burst=int(c["api"]["rate_limit"]["burst"]),
            page_size_default=int(c["api"]["pagination"]["default_limit"]),
            page_size_max=int(c["api"]["pagination"]["max_limit"]),
            db_pool_size=int(c["database"]["pool_size"]),
            db_max_overflow=int(c["database"]["max_overflow"]),
            db_pool_timeout_s=float(c["database"]["pool_timeout_seconds"]),
            db_statement_timeout_ms=int(c["database"]["statement_timeout_ms"]),
            db_lock_timeout_ms=int(c["database"]["lock_timeout_ms"]),
            db_connect_timeout_s=int(c["database"]["connect_timeout_seconds"]),
            simulation_epoch=epoch.astimezone(UTC),
            require_approved_policy=bool(c["model"]["require_approved_policy"]),
        )
        values.update(overrides)
        return cls(**values)


@dataclass(frozen=True)
class StreamingConfig:
    """``configs/streaming.yaml`` as typed values."""

    topic_ingested: str
    topic_scored: str
    topic_labeled: str
    topic_dlq: str
    partitions: int
    replication_factor: int
    retention_ms: int
    producer: dict[str, Any]
    max_attempts: int
    backoff_initial_s: float
    backoff_max_s: float
    pause_on_failure_s: float
    heartbeat_interval_s: float
    lag_report_interval_s: float
    session_timeout_ms: int
    max_poll_interval_ms: int
    relay_batch_size: int
    relay_poll_interval_s: float
    relay_max_attempts_before_alert: int
    namespace: str
    stat_buckets: int
    dedupe_ttl_s: int
    window_key_ttl_s: int
    redis_socket_timeout_s: float
    redis_connect_timeout_s: float
    heartbeat_timeout_s: float
    max_pipeline_delay_s: float
    max_consumer_lag_messages: int
    max_consumer_stall_s: float
    serving_feature_source: str
    replay_rate_per_second: float
    replay_barrier_timeout_s: float

    @classmethod
    def load(cls, **overrides: Any) -> StreamingConfig:
        c = load_config("streaming")
        t, con, rel, st, fr = c["topics"], c["consumer"], c["relay"], c["online_store"], c["freshness"]
        values = dict(
            topic_ingested=t["ingested"], topic_scored=t["scored"], topic_labeled=t["labeled"], topic_dlq=t["dlq"],
            partitions=int(t["partitions"]), replication_factor=int(t["replication_factor"]),
            retention_ms=int(t["retention_ms"]), producer=dict(c["producer"]),
            max_attempts=int(con["max_attempts"]), backoff_initial_s=float(con["backoff_initial_s"]),
            backoff_max_s=float(con["backoff_max_s"]), pause_on_failure_s=float(con["pause_on_failure_s"]),
            heartbeat_interval_s=float(con["heartbeat_interval_s"]),
            lag_report_interval_s=float(con["lag_report_interval_s"]),
            session_timeout_ms=int(con["session_timeout_ms"]), max_poll_interval_ms=int(con["max_poll_interval_ms"]),
            relay_batch_size=int(rel["batch_size"]), relay_poll_interval_s=float(rel["poll_interval_s"]),
            relay_max_attempts_before_alert=int(rel["max_attempts_before_alert"]),
            namespace=str(st["namespace"]), stat_buckets=int(st["stat_buckets"]),
            dedupe_ttl_s=int(st["dedupe_ttl_s"]), window_key_ttl_s=int(st["window_key_ttl_s"]),
            redis_socket_timeout_s=float(st["socket_timeout_s"]),
            redis_connect_timeout_s=float(st["socket_connect_timeout_s"]),
            heartbeat_timeout_s=float(fr["heartbeat_timeout_s"]),
            max_pipeline_delay_s=float(fr["max_pipeline_delay_s"]),
            max_consumer_lag_messages=int(fr["max_consumer_lag_messages"]),
            max_consumer_stall_s=float(fr["max_consumer_stall_s"]),
            serving_feature_source=str(c["serving"]["feature_source"]),
            replay_rate_per_second=float(c["replay"]["rate_per_second"]),
            replay_barrier_timeout_s=float(c["replay"]["barrier_timeout_s"]),
        )
        values.update(overrides)
        if values["serving_feature_source"] not in ("postgres", "redis"):
            raise ValueError("serving.feature_source must be 'postgres' or 'redis'")
        return cls(**values)


def ensure_directories() -> None:
    """Create the working directories used by the pipelines."""
    for rel in [
        "data/raw",
        "data/interim",
        "data/processed",
        "data/synthetic",
        "logs",
        "reports/eda",
        "reports/model_evaluation",
        "models",
    ]:
        (PROJECT_ROOT / rel).mkdir(parents=True, exist_ok=True)
