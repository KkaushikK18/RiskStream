"""Disposable load-test environment: its own PostgreSQL database, API keys and API process.

Never touches the demonstration database `riskstream`. Every database this module creates is named
`riskstream_load_<tag>` and is dropped by `Stack.close()` unless the run asks to keep it.

    with Stack.create(tag, paysim=True, ieee=False) as stack:   # migrate, grant, seed PaySim history
        stack.start_api()                                        # python -m riskstream.cli serve --port 8100
        ...

The API runs exactly as `run_console.py` starts it (same CLI, same Uvicorn settings, INFO logging), but with:
* DATABASE_URL = the application role on the disposable database (least privilege, as in production),
* REDIS_URL    = Redis database 14 (tests use 15, the demo uses 0),
* API_KEYS     = keys generated for this run only (scorer, reader, labeler); never written to reports.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def hash_key(key: str) -> str:
    """Same as riskstream.api.security.hash_key (SHA-256 hex); duplicated so the measuring process stays small."""
    import hashlib

    return hashlib.sha256(key.encode("utf-8")).hexdigest()

PORT = 8100
REDIS_DB = "14"
NAME = re.compile(r"^riskstream_load_[a-z0-9]{6,32}$")
# PaySim history the scoring features need: the 168-hour window before the first test step (670).
PAYSIM_HISTORY = (502, 669)


def database_name(tag: str) -> str:
    name = f"riskstream_load_{tag}"
    if not NAME.match(name):
        raise ValueError(f"Unsafe load database name {name!r}")
    return name


def _compose(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", "exec", "-T", "postgres", *args], cwd=PROJECT_ROOT,
                          capture_output=True, text=True, check=check)


@dataclass
class Stack:
    tag: str
    database: str
    owner_url: str
    app_url: str
    redis_url: str | None
    keys: dict[str, str]
    ieee: bool
    keep: bool = False
    scorer_rate: float | None = None      # per-key limit for the load scorer; None = the configured default
    api: subprocess.Popen | None = None
    api_log: Path | None = None
    info: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ database

    @classmethod
    def create(cls, tag: str, *, paysim: bool = True, ieee: bool = False, keep: bool = False,
               scorer_rate: float | None = None) -> Stack:
        from riskstream.config import Settings

        s = Settings()
        if not s.migration_database_url or not s.database_url:
            raise SystemExit("MIGRATION_DATABASE_URL and DATABASE_URL must be set in .env")
        name = database_name(tag)
        owner = make_url(s.migration_database_url).set(host="127.0.0.1", port=5433, database=name)
        app = make_url(s.database_url).set(host="127.0.0.1", port=5433, database=name)
        redis = (s.redis_url.rsplit("/", 1)[0] + "/" + REDIS_DB) if s.redis_url else None
        keys = {role: secrets.token_urlsafe(32) for role in ("scorer", "reader", "labeler")}
        stack = cls(tag, name, owner.render_as_string(hide_password=False), app.render_as_string(hide_password=False),
                    redis, keys, ieee, keep, scorer_rate)
        t0 = time.perf_counter()
        _compose("createdb", "-U", "postgres", "-O", "riskstream_owner", name)
        try:
            from riskstream.storage.admin import upgrade

            upgrade(stack.owner_url)
            stack._grant_app_role()
            if paysim:
                stack.info["paysim_history"] = stack._seed_paysim()
        except BaseException:
            stack.close(force_drop=True)
            raise
        stack.info["prepare_seconds"] = round(time.perf_counter() - t0, 1)
        return stack

    def _grant_app_role(self) -> None:
        # Default privileges for the app role are per database (roles.sql sets them on `riskstream` only).
        engine = create_engine(self.owner_url)
        with engine.begin() as c:
            c.execute(text("GRANT CONNECT ON DATABASE " + self.database + " TO riskstream_app"))
            c.execute(text("GRANT USAGE ON SCHEMA public TO riskstream_app"))
            c.execute(text("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO riskstream_app"))
            c.execute(text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO riskstream_app"))
        engine.dispose()

    def _seed_paysim(self) -> dict:
        from riskstream.storage.admin import admin_engine, seed_history

        engine = admin_engine(self.owner_url)
        try:
            lo, hi = PAYSIM_HISTORY
            return seed_history(engine, "paysim", from_step=lo, until_step=hi) | {"steps": [lo, hi]}
        finally:
            engine.dispose()

    def engine(self):
        return create_engine(self.owner_url)

    # ------------------------------------------------------------------ API process

    def api_overrides(self) -> dict[str, str]:
        """Environment variables that point the API at this stack (merged over the caller's environment)."""
        entries = [{"name": f"load-{role}", "roles": [role], "sha256": hash_key(key)} for role, key in self.keys.items()]
        if self.scorer_rate:
            for e in entries:
                if e["roles"] == ["scorer"]:
                    e["rate_per_second"] = self.scorer_rate
        env = dict(DATABASE_URL=self.app_url, MIGRATION_DATABASE_URL=self.owner_url,
                   API_KEYS=json.dumps(entries), ROLLOUT_CANDIDATES="{}", INSTANCE_ID=f"load-{self.tag}",
                   API_BASE_URL=f"http://127.0.0.1:{PORT}", PYTHONIOENCODING="utf-8",
                   WORKER_API_KEY=self.keys["scorer"], LABELER_API_KEY=self.keys["labeler"])
        if self.redis_url:
            env["REDIS_URL"] = self.redis_url
        if self.ieee:
            from riskstream.features.ieee_cis import features_dir
            from scripts.audit_ieee_serving import POLICY, VERSION

            env.update(IEEE_MODEL_BUNDLE_PATH=str(PROJECT_ROOT / "models" / "candidates" / VERSION),
                       IEEE_POLICY_PATH=str(PROJECT_ROOT / POLICY), IEEE_FEATURES_PATH=str(features_dir()))
        else:
            env.update(IEEE_MODEL_BUNDLE_PATH="", IEEE_POLICY_PATH="", IEEE_FEATURES_PATH="")
        return env

    def api_env(self) -> dict[str, str]:
        return dict(os.environ, **self.info.get("api_overrides") or self.api_overrides())

    # ------------------------------------------------------------------ hand-over between processes

    def save(self, path: Path) -> None:
        """Write the stack for the measuring process. Contains run-only keys: keep under logs/ (git-ignored)."""
        self.info["api_overrides"] = self.api_overrides()
        data = {k: getattr(self, k) for k in ("tag", "database", "owner_url", "app_url", "redis_url", "keys", "ieee", "keep",
                                               "scorer_rate")}
        path.write_text(json.dumps(data | {"info": self.info}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Stack:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not NAME.match(data["database"]):
            raise ValueError("Not a load database")
        return cls(**data)

    def start_api(self, log_dir: Path, timeout_s: float = 180) -> float:
        """Start the API; return seconds until /health/ready answered (startup includes model loading)."""
        self.api_log = log_dir / "api.log"
        t0 = time.perf_counter()
        self.api = subprocess.Popen([sys.executable, "-m", "riskstream.cli", "serve", "--port", str(PORT)],
                                    cwd=PROJECT_ROOT, env=self.api_env(), stdout=self.api_log.open("w", encoding="utf-8"),
                                    stderr=subprocess.STDOUT)
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", trust_env=False, timeout=5) as c:
            while time.perf_counter() - t0 < timeout_s:
                if self.api.poll() is not None:
                    raise RuntimeError(f"API exited during startup (code {self.api.returncode}); see {self.api_log}")
                try:
                    r = c.get("/health/ready")
                    if r.status_code == 200 and (not self.ieee or c.get("/health/models/ieee_cis").status_code == 200):
                        return round(time.perf_counter() - t0, 2)
                except httpx.TransportError:
                    pass
                time.sleep(0.5)
        raise RuntimeError(f"API not ready after {timeout_s} s; see {self.api_log}")

    def stop_api(self) -> None:
        if self.api is not None and self.api.poll() is None:
            self.api.terminate()
            try:
                self.api.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.api.kill()
        self.api = None

    # ------------------------------------------------------------------ lifecycle

    def close(self, force_drop: bool = False) -> None:
        self.stop_api()
        if self.keep and not force_drop:
            return
        if not NAME.match(self.database):
            raise ValueError("Refusing to drop a database that is not a load database")
        _compose("dropdb", "-U", "postgres", "--if-exists", "--force", self.database, check=False)

    def __enter__(self) -> Stack:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def leftover_databases() -> list[str]:
    out = _compose("psql", "-U", "postgres", "-Atc",
                   "select datname from pg_database where datname like 'riskstream_load_%'", check=False).stdout
    return [n for n in out.split() if NAME.match(n)]
