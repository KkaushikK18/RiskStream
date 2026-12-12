"""Bounded shadow work and deterministic canary decisions for one dataset."""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from time import perf_counter

from riskstream.inference.release import MAX_MS, MIN_PAIRS, active, guard, samples, selected, transition
from riskstream.monitoring import metrics
from riskstream.storage.database import utcnow
from riskstream.storage.models import PredictionRow
from riskstream.storage.repositories.events import add_audit_event

log = logging.getLogger(__name__)


@dataclass
class Attempt:
    generation: int
    key: str
    features: dict
    data: dict
    shadow: bool
    served: bool = False


class Rollout:
    def __init__(self, sessions, candidate):
        self.sessions = sessions
        self.candidate = candidate
        self.dataset = candidate.dataset
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rollout")
        self.slots = threading.BoundedSemaphore(128)

    def choose(self, session, key, features, amount, probability, decision, scenario=None):
        base = self.candidate.baseline
        row = active(session, self.dataset)
        if not row or row.rollout["mode"] == "baseline":
            metrics.ROLLOUT_PERCENT.labels(self.dataset).set(0)
            return base, probability, decision, None
        cfg = row.rollout
        if cfg["identity"] != self.candidate.identity:
            self.revert(session, row.id, "artifact_mismatch")
            return base, probability, decision, None
        metrics.ROLLOUT_PERCENT.labels(self.dataset).set(cfg["percent"])
        shadow = cfg["mode"] == "shadow"
        if not shadow and not selected(key, cfg["percent"]):
            return base, probability, decision, None
        data = dict(key=key, scenario=scenario, amount=amount, base_p=probability,
                    base_decision=decision.decision, role="shadow" if shadow else "canary")
        attempt = Attempt(row.id, key, features, data, shadow)
        if shadow:
            return base, probability, decision, attempt
        start = perf_counter()
        try:
            if not self.slots.acquire(blocking=False):
                raise RuntimeError("Queue full")
            future = self.pool.submit(self.candidate.score, features, amount)
            future.add_done_callback(lambda _: self.slots.release())
            p, d = future.result(timeout=MAX_MS / 1000)
            data.update(p=p, decision=d.decision, ms=(perf_counter() - start) * 1000)
        except TimeoutError:
            data["error"] = "latency"
        except Exception:
            data["error"] = "candidate_error"
        current = active(session, self.dataset, lock=True)
        if not current or current.id != row.id:
            return base, probability, decision, None
        reason = data.get("error") or guard([data, *samples(session, row.id, MIN_PAIRS - 1)], cfg["review_limit"])
        if reason:
            data["fallback"] = reason
            self.revert(session, row.id, reason)
            return base, probability, decision, attempt
        attempt.served = True
        return self.candidate.model, p, d, attempt

    def revert(self, session, generation, reason):
        if transition(session, self.dataset, "automatic", reason=reason, expected=generation):
            metrics.ROLLOUT_PERCENT.labels(self.dataset).set(0)
            metrics.ROLLOUT_ROLLBACKS.labels(self.dataset, reason).inc()

    def save(self, session, attempt):
        data = attempt.data
        add_audit_event(session, f"rollout.sample.{attempt.generation}", "scorer", attempt.key,
                        data | {"served": attempt.served})
        if "error" in data:
            metrics.ROLLOUT_FAILURES.labels(self.dataset, data["error"]).inc()
        else:
            metrics.ROLLOUT_LATENCY.labels(self.dataset).observe(data["ms"] / 1000)
            for side, field in (("baseline", "base_decision"), ("candidate", "decision")):
                metrics.ROLLOUT_SAMPLES.labels(self.dataset, side, data[field]).inc()

    def submit(self, attempt):
        if not attempt or not attempt.shadow:
            return
        if not self.slots.acquire(blocking=False):
            metrics.ROLLOUT_FAILURES.labels(self.dataset, "queue_full").inc()
            return
        try:
            self.pool.submit(self.observe, attempt)
        except Exception:
            self.slots.release()
            metrics.ROLLOUT_FAILURES.labels(self.dataset, "submit").inc()

    def observe(self, attempt):
        data = attempt.data
        try:
            start = perf_counter()
            try:
                p, decision = self.candidate.score(attempt.features, data["amount"])
                data.update(p=p, decision=decision.decision, ms=(perf_counter() - start) * 1000)
            except Exception:
                data["error"] = "candidate_error"
            with self.sessions.begin() as s:
                if self.dataset == "paysim" and not data.get("error"):
                    from riskstream.storage.repositories.transactions import get_prediction

                    original = get_prediction(s, attempt.key)
                    m = self.candidate.model
                    s.add(PredictionRow(transaction_id=attempt.key, role="shadow", model_version=m.model_version,
                                        policy_version=m.policy.policy_version, feature_version=m.feature_version,
                                        fraud_probability=p, decision=decision.decision, risk_level=decision.risk_level,
                                        features=original.features, feature_latency_ms=original.feature_latency_ms,
                                        inference_latency_ms=data["ms"], instance_id=original.instance_id,
                                        scored_at=utcnow(), feature_source=original.feature_source))
                self.save(s, attempt)
        except Exception:
            metrics.ROLLOUT_FAILURES.labels(self.dataset, "storage").inc()
            log.exception("Shadow write failed")
        finally:
            self.slots.release()
