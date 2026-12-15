"""Diagnostic: PostgreSQL round-trip and commit latency from the host, alone and with concurrent writers.

    python -m loadtest.db_probe

Uses a throwaway `riskstream_load_probe<hex>` database (dropped afterwards). Measures
* `SELECT 1` round trips (network + protocol, no disk),
* single-row INSERT + COMMIT (adds the WAL flush that every scoring commit pays),
* the same commit with 1, 5 and 16 concurrent writers (5 = the 9.4 baseline concurrency, 16 = the API pool).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from loadtest import environment
from loadtest.run import exact_quantiles
from loadtest.stack import _compose, database_name


def _timed(engine, sql: str, n: int, commit: bool, out: list[float]) -> None:
    with engine.connect() as c:
        for i in range(n):
            t = time.perf_counter()
            c.execute(text(sql), {"v": i})
            if commit:
                c.commit()
            out.append((time.perf_counter() - t) * 1000)


def concurrent(engine, sql: str, writers: int, per_writer: int) -> dict:
    samples: list[float] = []
    threads = [threading.Thread(target=_timed, args=(engine, sql, per_writer, True, samples)) for _ in range(writers)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.perf_counter() - t0
    return exact_quantiles(samples) | {"writers": writers, "commits_per_s": round(len(samples) / wall, 1)}


def main() -> int:
    from riskstream.config import Settings

    name = database_name("probe" + uuid.uuid4().hex[:8])
    url = make_url(Settings().migration_database_url).set(host="127.0.0.1", port=5433, database=name)
    _compose("createdb", "-U", "postgres", "-O", "riskstream_owner", name)
    engine = create_engine(url.render_as_string(hide_password=False), pool_size=20, max_overflow=0)
    try:
        with engine.begin() as c:
            c.execute(text("CREATE TABLE probe (id bigserial PRIMARY KEY, v int, payload text)"))
            settings = dict(c.execute(text("SELECT name, setting FROM pg_settings WHERE name IN "
                                           "('synchronous_commit','fsync','wal_sync_method','shared_buffers',"
                                           "'max_connections','commit_delay')")).all())
        rt: list[float] = []
        _timed(engine, "SELECT 1", 500, False, rt)
        insert = "INSERT INTO probe (v, payload) VALUES (:v, repeat('x', 4000))"   # about one IEEE fields blob
        single: list[float] = []
        _timed(engine, insert, 500, True, single)
        result = {"recorded_at": datetime.now(UTC).isoformat(), "machine": environment.machine(),
                  "postgres_settings": settings, "select_1": exact_quantiles(rt), "insert_commit": exact_quantiles(single),
                  "concurrent_commit": [concurrent(engine, insert, w, 200) for w in (1, 5, 16)]}
    finally:
        engine.dispose()
        _compose("dropdb", "-U", "postgres", "--if-exists", "--force", name, check=False)
    folder = environment.REPORTS / "9_4_baseline"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-db-probe.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "machine"}, indent=2))
    print(f"Written: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
