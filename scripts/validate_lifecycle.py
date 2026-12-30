"""Run the Phase 7.5 exit checks against the local Compose services."""

import argparse
import os
import subprocess
import sys
from uuid import uuid4
from xml.etree import ElementTree

from sqlalchemy.engine import make_url

from riskstream.config import PROJECT_ROOT, Settings

CHECKS = [
    "tests/integration/test_ieee_pipeline.py",
    "tests/integration/test_postgres.py",
    "tests/integration/test_kafka_pipeline.py",
    "tests/integration/test_online_store_redis.py",
    "tests/api/test_feature_source.py",
    "tests/feature_parity",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--console", action="store_true", help="Run the Phase 8.5.14 console checks instead")
    mode.add_argument("--recovery", action="store_true", help="Run isolated Phase 9.9 integration checks")
    mode.add_argument("--release", action="store_true", help="Run the Phase 8 release checks instead")
    args = parser.parse_args()
    checks = ["tests/api/test_release.py", "tests/integration/test_release.py"] if args.release else CHECKS
    phase = "phase_8" if args.release else "phase_7_5_10"
    if args.console:
        checks = ["tests/api/test_governance.py", "tests/api/test_release.py", "tests/unit/test_drift.py", "tests/api/test_console_performance.py", "tests/api/test_console_clock.py", "tests/api/test_cases.py", "tests/api/test_policy_lab.py", "tests/api/test_explanation.py", "tests/api/test_console.py", "tests/integration/test_console.py",
                  "tests/integration/test_postgres.py::test_schema_matches_models"]
        phase = "phase_8_5_14"
        subprocess.run(["node", "tests/guide.cjs"], cwd=PROJECT_ROOT, check=True)
    if args.recovery:
        phase = "phase_9/9_9_recovery"
        checks = ["tests/integration/test_console.py", "tests/integration/test_kafka_pipeline.py",
                  "tests/integration/test_release.py", "tests/api/test_release.py", "tests/api/test_feature_source.py",
                  "tests/streaming/test_consumer_runner.py", "tests/streaming/test_store_lost.py"]
    settings = Settings()
    if not settings.admin_database_url or not settings.redis_url:
        raise SystemExit("Set the local migration database and Redis URLs in .env first")
    name = "riskstream_validation_" + uuid4().hex
    folder = PROJECT_ROOT / "reports" / phase / name
    folder.mkdir(parents=True)
    db = make_url(settings.admin_database_url).set(host="127.0.0.1", port=5433, database=name)
    redis = make_url(settings.redis_url).set(host="127.0.0.1", port=6379, database="15")
    env = dict(os.environ, RISKSTREAM_TEST_DATABASE_URL=db.render_as_string(hide_password=False),
               RISKSTREAM_TEST_REDIS_URL=redis.render_as_string(hide_password=False),
               RISKSTREAM_TEST_KAFKA="127.0.0.1:19092", RISKSTREAM_TEST_IEEE="1",
               RISKSTREAM_VALIDATION_DIR=str(folder), PYTEST_ADDOPTS="")
    if args.console or args.recovery:
        env["RISKSTREAM_BROWSER_TEST"] = "1"
    compose = ["docker", "compose", "exec", "-T", "postgres"]
    subprocess.run([*compose, "createdb", "-U", "postgres", "-O", "riskstream_owner", name],
                   cwd=PROJECT_ROOT, check=True)
    try:
        xml = folder / "checks.xml"
        print(f"Writing validation evidence to {folder}", flush=True)
        subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={xml}", *checks],
                       cwd=PROJECT_ROOT, env=env, check=True)
        if ElementTree.parse(xml).find(".//skipped") is not None:
            raise SystemExit("Incomplete validation: one or more checks skipped")
        expected_files = () if args.release else ("val-0.json", "test-10000.json")
        for expected in (("browser.json",) if args.console or args.recovery else expected_files):
            if not (folder / expected).is_file():
                raise SystemExit(f"Missing evidence: {expected}")
    finally:
        subprocess.run([*compose, "dropdb", "-U", "postgres", name], cwd=PROJECT_ROOT, check=True)


if __name__ == "__main__":
    main()
