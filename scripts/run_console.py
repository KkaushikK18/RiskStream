"""Start the local replay stack with a single operator command."""

import argparse
import os
import subprocess
import sys
import time

import httpx
from sqlalchemy import create_engine, text

from riskstream.api.security import ApiKeyAuthenticator
from riskstream.config import PROJECT_ROOT, Settings
from riskstream.features.ieee_cis import features_dir
from scripts.audit_ieee_serving import POLICY, VERSION


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", default="demo")
    parser.add_argument("--analyst", default="demo-analyst", help="Named analyst for the local demonstration")
    parser.add_argument("--check", action="store_true", help="Check configuration without starting services")
    args = parser.parse_args()
    local = "http://127.0.0.1:8000"
    env = dict(os.environ, API_BASE_URL=local)
    settings = Settings()
    env.update(IEEE_MODEL_BUNDLE_PATH=str(settings.ieee_model_bundle_path or PROJECT_ROOT / "models/candidates" / VERSION),
               IEEE_POLICY_PATH=str(settings.ieee_policy_path or PROJECT_ROOT / POLICY),
               IEEE_FEATURES_PATH=str(settings.ieee_features_path or features_dir()))
    if not settings.database_url or not settings.kafka_bootstrap_servers:
        raise SystemExit("Configure the local database and broker in .env")
    ApiKeyAuthenticator(settings.api_keys).authenticate(settings.worker_api_key, "scorer")
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        conn.execute(text("SELECT analyst FROM console_sessions LIMIT 1"))
    engine.dispose()
    if args.check:
        from riskstream.config import AppConfig
        from riskstream.features.registry import get_registry
        from riskstream.inference.runtimes import load_runtimes

        configured = Settings(ieee_model_bundle_path=env["IEEE_MODEL_BUNDLE_PATH"],
                              ieee_policy_path=env["IEEE_POLICY_PATH"], ieee_features_path=env["IEEE_FEATURES_PATH"])
        runtime = load_runtimes(configured, get_registry(), AppConfig.load().require_approved_policy)["ieee_cis"]
        if runtime.model is None:
            raise SystemExit("Cannot load IEEE model or feature metadata")
        print("Console schema, worker credentials and IEEE artifacts verified.")
        return
    cli = [sys.executable, "-m", "riskstream.cli"]
    children = []

    def start(*command):
        children.append(subprocess.Popen([*cli, *command], cwd=PROJECT_ROOT, env=env))

    def healthy():
        for child in children:
            if child.poll() is not None:
                raise SystemExit(f"{child.args[3]} exited unexpectedly")

    try:
        start("serve")
        deadline = time.monotonic() + 120
        with httpx.Client(base_url=local, trust_env=False) as client:
            while time.monotonic() < deadline:
                healthy()
                try:
                    client.get("/health/models/ieee_cis").raise_for_status()
                    client.get("/console").raise_for_status()
                    break
                except httpx.TransportError:
                    time.sleep(0.5)
            else:
                raise SystemExit("Console API startup timed out")
        start("run-scoring-worker", "--dataset", "ieee_cis")
        start("run-relay")
        start("run-console")
        subprocess.run([*cli, "console-pair", "--owner", args.owner, "--analyst", args.analyst], cwd=PROJECT_ROOT, env=env, check=True)
        print(f"Open {local}/console in this browser. Press Ctrl+C to stop.", flush=True)
        while True:
            healthy()
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for child in reversed(children):
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=10)


if __name__ == "__main__":
    main()
