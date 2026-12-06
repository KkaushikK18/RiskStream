"""How much does the review queue vary day to day? (validation only; the test split is never read)

A policy that fills the review queue exactly to its limit on validation has no slack: any
noise or drift pushes the queue over. This script measures, at the policy's fixed thresholds,
the daily share of payments sent to REVIEW on validation days, and derives the headroom
(the share of the limit left unused when planning) that keeps the 95th percentile day at or
below the limit.

    python scripts/review_queue_analysis.py --dataset ieee_cis --bundle <bundle dir> [--policy <policy.json>]

The headroom covers day-to-day noise only. Drift between periods cannot be measured from one
validation period; it is handled by the ReviewQueueOverCapacity alert and, later, by
capacity-aware cutoffs (Phase 7).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from riskstream.config import thresholds_config  # noqa: E402
from riskstream.features.offline import load_features, registry_for  # noqa: E402
from riskstream.models.artifacts import load_bundle  # noqa: E402

DAY_COLUMN = {"ieee_cis": "day", "paysim": "step"}


def daily_review_shares(review_flag: np.ndarray, day: np.ndarray, per: int = 1) -> np.ndarray:
    """Share of payments in REVIEW for each block of ``per`` consecutive days/steps."""
    block = (day - day.min()) // per
    out = []
    for b in np.unique(block):
        m = block == b
        out.append(review_flag[m].mean())
    return np.array(out)


def headroom_for(shares: np.ndarray, quantile: float = 0.95) -> dict:
    """Headroom so that the ``quantile`` day stays within the limit when the mean is planned at limit*(1-h)."""
    mean, q = float(shares.mean()), float(np.quantile(shares, quantile))
    ratio = q / mean if mean > 0 else float("nan")
    return {"mean": mean, "std": float(shares.std(ddof=1)), "p_quantile": q, "quantile": quantile,
            "quantile_over_mean": ratio, "headroom": 1.0 - 1.0 / ratio if ratio == ratio and ratio > 1 else 0.0,
            "days": int(len(shares)), "min": float(shares.min()), "max": float(shares.max())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="ieee_cis")
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--policy", help="policy JSON whose thresholds are used (default: the newest in models/policies)")
    ap.add_argument("--out", default=str(ROOT / "reports" / "experiments" / "review_queue_headroom.json"))
    args = ap.parse_args()

    bundle_dir = Path(args.bundle)
    reg = registry_for(args.dataset)
    meta = json.loads((bundle_dir / "metadata.json").read_text())
    bundle = load_bundle(bundle_dir, reg.schema_hash(meta["feature_set"]))
    policy_path = Path(args.policy) if args.policy else sorted(
        (ROOT / "models" / "policies" / bundle.model_version).glob("policy-*.json"))[-1]
    pol = json.loads(policy_path.read_text())
    th = pol["thresholds"]

    val = load_features(args.dataset, "val")
    p = bundle.predict_proba(val.select(bundle.feature_names).to_numpy().astype(np.float32))
    review = ((p >= th["review"]) & (p < th["decline"])).astype(float)
    day = val[DAY_COLUMN[args.dataset]].to_numpy()

    daily = daily_review_shares(review, day)
    result = {"dataset": args.dataset, "policy": policy_path.name, "thresholds": th, "split_used": "val only",
              "overall_review_share": float(review.mean()), "daily": headroom_for(daily),
              "daily_shares": [round(float(x), 5) for x in daily]}
    half = len(daily) // 2
    result["first_half_mean"], result["second_half_mean"] = float(daily[:half].mean()), float(daily[half:].mean())
    # Overdispersion: the binomial noise a perfectly steady process would show, for comparison.
    per_day = len(review) / len(daily)
    p0 = float(review.mean())
    result["binomial_std"] = float(np.sqrt(p0 * (1 - p0) / per_day))
    result["payments_per_day"] = float(per_day)

    # What queue the limit allows if the planned mean is limit * (1 - headroom)
    cfg = thresholds_config(args.dataset)
    limit = float(cfg["policy"]["max_review_rate"])
    h = result["daily"]["headroom"]
    result["limit"] = limit
    result["planned_queue_with_headroom"] = limit * (1 - h)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2))
    d = result["daily"]
    print(f"{len(daily)} validation days, {per_day:,.0f} payments/day, review share {result['overall_review_share']:.3%}")
    print(f"daily share: mean {d['mean']:.3%} std {d['std']:.3%} (binomial std {result['binomial_std']:.3%}) "
          f"min {d['min']:.3%} max {d['max']:.3%} p95 {d['p_quantile']:.3%}")
    print(f"first half mean {result['first_half_mean']:.3%}, second half mean {result['second_half_mean']:.3%}")
    print(f"p95 day / mean = {d['quantile_over_mean']:.3f} -> headroom {h:.1%}; limit {limit:.1%} -> plan the "
          f"queue at {result['planned_queue_with_headroom']:.2%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
