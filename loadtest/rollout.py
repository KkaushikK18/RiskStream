"""Phase 9.10. Matched IEEE-CIS HTTP probes in a disposable database."""

import argparse
import json
import os
import socket
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import psutil
from sqlalchemy import text

from loadtest.environment import load_config
from loadtest.monitor import Sampler, summarize_samples
from loadtest.run import exact_quantiles
from loadtest.safety import SafetyGuard
from loadtest.stack import PROJECT_ROOT, Stack
from riskstream.inference.release import MIN_PAIRS, STEPS, active, samples, selected, transition
from riskstream.storage.repositories.ieee_replay import event_key

DATASET = "ieee_cis"
CHALLENGER = "20261209070706-ieee_cis-retrain-lightgbm_no_behavior"
CLOCK = time.perf_counter


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def routed(body, percent):
    return selected(event_key(body["scenario_id"], body["transaction_id"]), percent)


def supplemental(bodies, percent, needed):
    """Route additional, unmeasured validation requests through the real gate."""
    require(0 < percent < 100 and 0 <= needed <= len(bodies), "Invalid supplemental cohort")
    for i, body in enumerate(bodies[:needed]):
        for salt in range(10000):
            item = body | {"scenario_id": f"fill_{percent}_{i}_{salt}"}
            if routed(item, percent):
                yield item
                break
        else:
            raise RuntimeError("No routing key")


def compare(baseline, current):
    require(len(baseline) == len(current) > 0, "Mismatched cohorts")
    differences = [round(b - a, 3) for a, b in zip(baseline, current, strict=True)]
    return dict(
        paired_ms=exact_quantiles(differences),
        p95_delta_ms=round(exact_quantiles(current)["p95_ms"] - exact_quantiles(baseline)["p95_ms"], 3),
    )


@contextmanager
def serve(stack, spec):
    import uvicorn

    from riskstream.api.main import create_app
    from riskstream.config import Settings

    env = stack.api_overrides()
    settings = Settings(
        _env_file=None,
        database_url=stack.app_url,
        redis_url=None,
        api_keys=json.loads(env["API_KEYS"]),
        instance_id="load-" + stack.tag,
        ieee_features_path=env["IEEE_FEATURES_PATH"],
        ieee_policy_path=env["IEEE_POLICY_PATH"],
        ieee_model_bundle_path=env["IEEE_MODEL_BUNDLE_PATH"],
        rollout_candidates={DATASET: spec} if spec else {},
    )
    app = create_app(settings)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = CLOCK() + 90
            while not server.started:
                require(thread.is_alive() and CLOCK() < deadline, "Startup failed")
                time.sleep(0.05)
            with httpx.Client(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                trust_env=False,
                headers={"X-API-Key": stack.keys["scorer"]},
                timeout=15,
            ) as client:
                yield client, app.state.sessions, app.state.rollouts[DATASET] if spec else None, app.state
        finally:
            server.should_exit = True
            thread.join(15)
            require(not thread.is_alive(), "Server did not stop")


def explanations(state, sessions, sampler):
    from riskstream.api.timeline import TRACE

    runtime = state.runtimes[DATASET]
    with sessions() as s:
        audit = dict(
            s.execute(
                text("SELECT subject,details FROM audit_events WHERE event_type=:event"), {"event": TRACE}
            ).all()
        )
        rows = s.execute(
            text(
                "SELECT transaction_id,result,features,amount FROM ieee_replay_scores WHERE scenario_id='baseline' ORDER BY id"
            )
        ).all()
    timing = []
    for tid, result, features, amount in rows:
        if sampler.guard.tripped:
            raise InterruptedError(sampler.guard.tripped)
        evidence = audit[event_key("baseline", tid)]["explanation"]
        start = CLOCK()
        explained = state.explainer.explain(
            runtime.model, runtime.registry, result, features, float(amount), evidence
        )
        timing.append(round((CLOCK() - start) * 1000, 3))
        require(
            explained["fingerprints_verified"] and explained["contributions"], "Missing verified explanation"
        )
    require(len(rows) == MIN_PAIRS, "Explanation coverage incomplete")
    return dict(cold_ms=timing[0], warm_ms=exact_quantiles(timing[1:]), verified=len(rows))


def run_profile(client, sessions, control, state, bodies, report, sampler):
    candidate = control.candidate if control else None
    report["baseline"] = state.runtimes[DATASET].model.model_version
    if candidate:
        report.update(
            candidate=candidate.model.model_version, candidate_policy=candidate.model.policy.policy_version
        )
    expected = {}
    references = {}
    baseline = []
    process = psutil.Process()

    def post(body, retry=False):
        if sampler.guard.tripped:
            raise InterruptedError(sampler.guard.tripped)
        start = CLOCK()
        r = client.post("/v1/ieee-cis/score", json=body)
        ms = round((CLOCK() - start) * 1000, 3)
        require(r.status_code == (200 if retry else 201), f"Unexpected HTTP {r.status_code}")
        data = r.json()
        key = body["scenario_id"], body["transaction_id"]
        require(key == (data["scenario_id"], data["transaction_id"]), "Wrong payment")
        signature = (data["role"], data["decision"], data["policy_version"], data["fraud_probability"])
        if retry:
            require(data["idempotent_replay"] and expected[key] == signature, "Retry changed")
        else:
            require(key not in expected, "Repeated payment")
            expected[key] = signature
        return data, ms

    def change(candidate=None, percent=0):
        with sessions.begin() as s:
            return transition(s, DATASET, "isolated-benchmark", candidate, percent).id

    def stage(name, percent=0, generation=None):
        print(name, flush=True)
        rows = []
        inference = []
        roles = {"champion": [], "canary": []}
        cpu = process.cpu_times()
        start = CLOCK()
        for i, original in enumerate(bodies):
            body = original | {"scenario_id": name}
            data, ms = post(body)
            role = "canary" if routed(body, percent) else "champion"
            require(data["role"] == role, "Unexpected route or rollback")
            require(data["model_version"] == report["baseline"], "Unexpected served model")
            if role == "canary":
                require(
                    (data["decision"], data["fraud_probability"]) == references[i][:2],
                    "Fixture changed score",
                )
            if role == "champion":
                signature = (data["decision"], data["fraud_probability"], data["policy_version"])
                require(references.setdefault(i, signature) == signature, "Baseline result changed")
            else:
                require(data["policy_version"] == candidate.model.policy.policy_version, "Wrong candidate")
            roles[role].append(ms)
            rows.append(ms)
            inference.append(data["latency"]["inference_ms"])
        before_drain = CLOCK()
        if control:
            control.pool.submit(lambda: None).result(timeout=15)
        elapsed = CLOCK() - start
        used = process.cpu_times()
        memory = process.memory_info()
        n = len(roles["canary"])
        paired = []
        if generation:
            with sessions() as s:
                paired = samples(s, generation)
                require(active(s, DATASET).id == generation, "Unexpected rollback")
            require(len(paired) == (len(bodies) if name == "shadow" else n), "Incomplete candidate audit")
            require(
                all(not p.get("error") and p["served"] == (name != "shadow") for p in paired),
                "Candidate error",
            )
        if not baseline:
            baseline.extend(rows)
        q = exact_quantiles(rows)
        record = dict(
            http_ms=q,
            inference_ms=exact_quantiles(inference),
            http_samples_ms=rows,
            by_role={k: exact_quantiles(v) for k, v in roles.items() if v},
            requested_percent=percent,
            pairs=len(paired),
            candidate_ms=exact_quantiles([p["ms"] for p in paired]) if paired else None,
            disagreements=sum(p["base_decision"] != p["decision"] for p in paired),
            cpu_ms_per_request=round(1000 * (used.user + used.system - cpu.user - cpu.system) / len(rows), 3),
            private_mb=round(getattr(memory, "private", memory.rss) / 2**20, 2),
            drain_ms=round((elapsed - (before_drain - start)) * 1000, 3),
            within_latency_targets=q["p95_ms"] <= report["p95_target_ms"]
            and q["p99_ms"] <= report["p99_target_ms"],
            **compare(baseline, rows),
        )
        report["stages"][name] = record
        print(name, q, "served", n, flush=True)
        if percent and percent < 100:
            needed = max(0, MIN_PAIRS - n)
            for body in supplemental(bodies, percent, needed):
                require(post(body)[0]["role"] == "canary", "Supplemental routing failed")
            record["extra_gate_requests"] = needed

    for b in bodies[:10]:
        post(b | {"scenario_id": "warm"})
    stage("baseline")
    if not control:
        report["tree_shap"] = explanations(state, sessions, sampler)
    else:
        generation = change(candidate)
        stage("shadow", generation=generation)
        if report["profile"] == "challenger":
            try:
                change(candidate, 1)
            except ValueError as exc:
                require("approval" in str(exc) or "evaluation" in str(exc), "Unexpected gate")
                report["blocked"] = str(exc)
            else:
                raise RuntimeError("Unapproved challenger advanced")
            change()
        else:
            for percent in STEPS:
                stage(f"canary_{percent}", percent, change(candidate, percent))
            saved = candidate.score

            def fail(*_):
                raise ArithmeticError("benchmark candidate fault")

            candidate.score = fail
            try:
                response, ms = post(bodies[0] | {"scenario_id": "rollback_probe"})
            finally:
                candidate.score = saved
            with sessions() as s:
                state = active(s, DATASET).rollout
                require(
                    response["role"] == "champion"
                    and state["mode"] == "baseline"
                    and state["reason"] == "candidate_error",
                    "Rollback failed",
                )
            _, retry_ms = post(bodies[0] | {"scenario_id": "canary_100"}, True)
            report["rollback"] = dict(
                failed_request_ms=ms, reason=state["reason"], retry_ms=retry_ms, retry_preserved=True
            )
    stage("restored")
    with sessions() as s:
        stored = {
            (a, b): (d["role"], d["decision"], d["policy_version"], d["fraud_probability"])
            for a, b, d in s.execute(text("SELECT scenario_id,transaction_id,result FROM ieee_replay_scores"))
        }
        events = s.execute(
            text("SELECT payload->>'scenario_id',payload->>'source_transaction_id' FROM outbox_events")
        ).all()
    require(expected == stored and sorted(expected) == sorted(events), "Storage reconciliation failed")
    report["reconciled"] = len(expected)


def main():
    from riskstream.streaming.ieee_replay import payments
    from scripts.audit_ieee_serving import POLICY

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=["plain", "challenger", "routing"])
    args = parser.parse_args()
    cfg = load_config()
    tag = uuid4().hex[:10]
    work = PROJECT_ROOT / "logs/loadtest" / tag
    work.mkdir(parents=True)
    out = (
        PROJECT_ROOT / "reports/phase_9/9_10_rollout" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + tag)
    )
    print(out, flush=True)
    if args.profile == "plain":
        spec = None
    elif args.profile == "challenger":
        spec = {"bundle": str(PROJECT_ROOT / "models/challengers" / CHALLENGER)}
    else:
        policy = json.loads((PROJECT_ROOT / POLICY).read_bytes())
        policy.update(
            policy_version="fixture-overhead", approval={"status": "approved", "approved_by": "isolated-test"}
        )
        path = work / "fixture.json"
        path.write_text(json.dumps(policy))
        spec = {"policy": str(path)}
    bodies = [p.model_dump(mode="json") for p in payments("probe", "val", 0, MIN_PAIRS)]
    require(len(bodies) == MIN_PAIRS, "Missing data")
    report = dict(
        profile=args.profile,
        complete=False,
        stages={},
        p95_target_ms=cfg["slo"]["ieee_score_p95_ms"],
        p99_target_ms=cfg["slo"]["score_p99_ms"],
    )
    with Stack.create(tag, paysim=False, ieee=True) as stack, serve(stack, spec) as args_api:
        available = psutil.virtual_memory().available / 2**20
        print("Available MB", int(available), flush=True)
        require(available >= cfg["safety"]["start_min_available_mb"], "Insufficient available memory")
        sampler = Sampler(SafetyGuard.from_config(cfg), {"app_and_client": os.getpid()}, docker_every=60)
        sampler.start()
        try:
            run_profile(*args_api, bodies, report, sampler)
        finally:
            sampler.stop()
            report["resources"] = summarize_samples(sampler.samples, "app_and_client")
            report["stop"] = sampler.guard.tripped
            report["complete"] = bool(report.get("reconciled")) and not report["stop"]
            out.mkdir(parents=True)
            (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    require(report["complete"], "Profile incomplete")


if __name__ == "__main__":
    # Reserve the usual load-test port as a local exclusion lock while HTTP uses an ephemeral port.
    with socket.socket() as lock:
        lock.bind(("127.0.0.1", 8100))
        main()
