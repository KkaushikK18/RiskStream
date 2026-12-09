"""Model performance per scoring week, on payments whose label has matured.

Pure functions on one DataFrame. No database, no model and no clock: ``as_of`` is a parameter, so every rule can be
tested exactly. See ADR 0015 for the design.

Two views of the same payments are reported side by side:

* **observed**: what the system can see. DECLINE payments never get a label and APPROVE payments that are legitimate
  never get one either, so only APPROVE and REVIEW payments count, and "fraud" means a known fraud label.
* **oracle**: the dataset's ground truth for every matured payment, including DECLINE. It exists only in a
  simulation. ``bias = oracle - observed`` is the selection bias of learning from labels.

A payment is **matured** when ``event_time + maturity <= as_of``. After that every label it will ever get has a
``label_time <= as_of``, so "no label" can be read as "legitimate". A label is **known** only if
``label_time <= as_of`` (the simulated "known at" time; ``available_at`` is never used). Payments inside the
maturity window are excluded from every performance number. Review share is the exception: decisions are known
immediately, so it uses all payments.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np
import polars as pl

from riskstream.labels.process import DECISIONS
from riskstream.models.evaluation import CostMatrix, calibration_metrics

MIN_MATURED_PAYMENTS = 200
WEEK = timedelta(days=7)
REQUIRED = ("transaction_id", "event_time", "decision", "probability", "amount", "is_fraud",
            "label_is_fraud", "label_time")


def validate_frame(frame: pl.DataFrame) -> None:
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise ValueError(f"frame is missing columns {missing}")
    bad = set(frame["decision"].unique().to_list()) - set(DECISIONS)
    if bad:
        raise ValueError(f"unknown decisions {sorted(bad)}")
    prob = frame["probability"].cast(pl.Float64)
    if prob.null_count() or prob.is_nan().any() or ((prob < 0) | (prob > 1)).any():
        raise ValueError("probability must be non-null and within [0, 1]")
    if frame["transaction_id"].n_unique() != len(frame):
        raise ValueError("transaction_id must be unique")


def week_index(event_time: pl.Series, epoch: datetime) -> pl.Series:
    """Whole weeks since ``epoch`` (week 0 starts at the epoch)."""
    us = event_time.dt.epoch("us").to_numpy()
    epoch_us = int(epoch.timestamp() * 1_000_000)
    return pl.Series("week", (us - epoch_us) // int(WEEK.total_seconds() * 1_000_000), dtype=pl.Int64)


def mark_maturity(frame: pl.DataFrame, as_of: datetime, maturity: timedelta) -> pl.DataFrame:
    """Add ``matured`` (event_time + maturity <= as_of) and ``known_fraud`` (a fraud label known at ``as_of``)."""
    return frame.with_columns(
        ((pl.col("event_time") + maturity) <= as_of).alias("matured"),
        (pl.col("label_is_fraud").fill_null(False) & pl.col("label_time").is_not_null()
         & (pl.col("label_time") <= as_of)).alias("known_fraud"),
    )


def decision_cost(decision: np.ndarray, y: np.ndarray, amount: np.ndarray, cm: CostMatrix) -> dict[str, float]:
    """Expected cost of given decisions, the same terms as ``models.evaluation.policy_cost``."""
    decision, fraud, amount = np.asarray(decision), np.asarray(y).astype(bool), np.asarray(amount, dtype=float)
    approve, review, decline = decision == "APPROVE", decision == "REVIEW", decision == "DECLINE"
    loss = cm.fraud_loss(amount)
    components = {
        "approved_fraud_loss": float(loss[approve & fraud].sum()),
        "reviewed_fraud_leakage": float((1 - cm.review_fraud_catch_rate) * loss[review & fraud].sum()),
        "review_cost": float(cm.review_cost * review.sum()),
        "false_decline_cost": float(cm.false_decline_loss(amount)[decline & ~fraud].sum()),
    }
    return {"total_cost": float(sum(components.values())), **components}


def _div(a: float, b: float) -> float | None:
    return None if b == 0 else float(a) / float(b)


def _calibration(y: np.ndarray, p: np.ndarray, n_bins: int) -> dict[str, Any] | None:
    if len(y) == 0:
        return None
    return calibration_metrics(y.astype(float), p, n_bins)


def _gap(y: np.ndarray, p: np.ndarray) -> dict[str, Any]:
    if len(y) == 0:
        return {"mean_predicted": None, "observed_rate": None, "gap": None}
    mean_p, rate = float(p.mean()), float(y.mean())
    return {"mean_predicted": mean_p, "observed_rate": rate, "gap": mean_p - rate}


def _null_view(kind: str) -> dict[str, Any]:
    base = {"precision": None, "recall": None, "cost": None, "cost_per_payment": None}
    return base | ({"precision_flagged": None, "recall_flagged": None, "recall_review": None}
                   if kind == "oracle" else {})


def _views(df: pl.DataFrame, cm: CostMatrix, n_bins: int, full_calibration: bool) -> dict[str, Any]:
    """Observed and oracle metrics for the matured payments in ``df``."""
    n = len(df)
    dec = df["decision"].to_numpy()
    p = df["probability"].to_numpy().astype(float)
    amount = df["amount"].to_numpy().astype(float)
    known = df["known_fraud"].to_numpy().astype(bool)
    approve, review, decline = dec == "APPROVE", dec == "REVIEW", dec == "DECLINE"
    seen = ~decline

    rf, af = int((review & known).sum()), int((approve & known).sum())
    obs_cost = decision_cost(dec[seen], known[seen], amount[seen], cm)
    observed = {
        "precision": _div(rf, review.sum()),
        "recall": _div(rf, rf + af),
        "cost": {k: v for k, v in obs_cost.items() if k != "false_decline_cost"} | {"false_decline_cost": None},
        "cost_total": obs_cost["total_cost"],
        "cost_per_payment": _div(obs_cost["total_cost"], n),
    }

    has_truth = df["is_fraud"].is_not_null().to_numpy()
    t = df["is_fraud"].fill_null(False).to_numpy().astype(bool) & has_truth
    flagged = review | decline
    ok = has_truth
    total_fraud = int((t & ok).sum())
    orc_cost = decision_cost(dec[ok], t[ok], amount[ok], cm)
    oracle = {
        "payments_with_truth": int(ok.sum()),
        "precision": _div((review & t).sum(), review[ok].sum()),
        "precision_flagged": _div((flagged & t).sum(), flagged[ok].sum()),
        "recall_review": _div((review & t).sum(), total_fraud),
        "recall_flagged": _div((flagged & t).sum(), total_fraud),
        "fraud": total_fraud,
        "cost": orc_cost,
        "cost_total": orc_cost["total_cost"],
        "cost_per_payment": _div(orc_cost["total_cost"], int(ok.sum())),
    }

    def diff(a: float | None, b: float | None) -> float | None:
        return None if a is None or b is None else a - b

    bias = {
        "precision": diff(oracle["precision"], observed["precision"]),
        "recall": diff(oracle["recall_review"], observed["recall"]),
        "cost": diff(oracle["cost_total"], observed["cost_total"]),
    }
    cal = {"observed": _gap(known[seen], p[seen]), "oracle": _gap(t[ok], p[ok])}
    if full_calibration:
        cal["observed"]["detail"] = _calibration(known[seen], p[seen], n_bins)
        cal["oracle"]["detail"] = _calibration(t[ok], p[ok], n_bins)
    return {
        "observed_payments": int(seen.sum()),
        "known_fraud": int(known[seen].sum()),
        "observed": observed, "oracle": oracle, "bias": bias, "calibration": cal,
    }


def _empty_views() -> dict[str, Any]:
    gap = {"mean_predicted": None, "observed_rate": None, "gap": None}
    return {"observed_payments": 0, "known_fraud": 0,
            "observed": _null_view("observed"), "oracle": _null_view("oracle"),
            "bias": {"precision": None, "recall": None, "cost": None},
            "calibration": {"observed": dict(gap), "oracle": dict(gap)}}


def _review_block(df: pl.DataFrame, limit: float | None) -> dict[str, Any]:
    n = len(df)
    share = _div(int((df["decision"] == "REVIEW").sum()), n)
    return {"review_share": share, "review_limit": limit,
            "over_limit": None if limit is None or share is None else bool(share > limit)}


def _section(frame: pl.DataFrame, cm: CostMatrix, limit: float | None, min_matured: int, n_bins: int,
             full_calibration: bool) -> dict[str, Any]:
    """Counts and metrics for one group of payments (a week, or everything)."""
    matured = frame.filter(pl.col("matured"))
    out: dict[str, Any] = {
        "payments": len(frame), "matured": len(matured), "unmatured_excluded": len(frame) - len(matured),
        "decisions": {d: int((frame["decision"] == d).sum()) for d in DECISIONS},
        **_review_block(frame, limit),
    }
    if len(matured) >= max(min_matured, 1):
        out |= _views(matured, cm, n_bins, full_calibration)
        out["insufficient"] = False
    else:
        out |= _empty_views()
        seen = matured.filter(pl.col("decision") != "DECLINE")
        out["observed_payments"], out["known_fraud"] = len(seen), int(seen["known_fraud"].sum())
        out["insufficient"] = True
    return out


def weekly_report(frame: pl.DataFrame, *, epoch: datetime, as_of: datetime, maturity: timedelta,
                  cost_matrix: CostMatrix, review_limit: float | None, min_matured: int = MIN_MATURED_PAYMENTS,
                  n_bins: int = 10) -> dict[str, Any]:
    """Weekly and overall performance on matured payments. Empty or all-unmatured input gives null metrics."""
    validate_frame(frame)
    if maturity < timedelta(0):
        raise ValueError("maturity must not be negative")
    frame = mark_maturity(frame, as_of, maturity)
    if len(frame):
        frame = frame.with_columns(week_index(frame["event_time"], epoch).alias("week"))
    else:
        frame = frame.with_columns(pl.lit(None, dtype=pl.Int64).alias("week"))
    has_period = "period" in frame.columns
    weeks = []
    for week in sorted(frame["week"].unique().to_list()):
        part = frame.filter(pl.col("week") == week)
        row = {"week": int(week), "week_start": (epoch + week * WEEK).date().isoformat(),
               "periods": sorted(part["period"].unique().to_list()) if has_period else [],
               **_section(part, cost_matrix, review_limit, min_matured, n_bins, full_calibration=False)}
        weeks.append(row)
    overall = _section(frame, cost_matrix, review_limit, 1, n_bins, full_calibration=True)
    return {
        "meta": {"epoch": epoch.isoformat(), "as_of": as_of.isoformat(),
                 "maturity_hours": maturity.total_seconds() / 3600.0, "min_matured": min_matured,
                 "review_limit": review_limit, "weeks": len(weeks),
                 "payments_without_truth": int(frame["is_fraud"].is_null().sum())},
        "weeks": weeks,
        "overall": overall,
    }


def _pct(x: float | None, digits: int = 1) -> str:
    return "n/a" if x is None else f"{100 * x:.{digits}f}%"


def _num(x: float | None, digits: int = 2) -> str:
    return "n/a" if x is None else f"{x:,.{digits}f}"


def render_markdown(report: dict[str, Any], title: str = "Performance on matured labels") -> str:
    m, o = report["meta"], report["overall"]
    L = [f"# {title}", "",
         "> The labels are simulated (`configs/labels.yaml`), not real chargebacks. The oracle uses the dataset's "
         "ground truth and exists only in a simulation. On IEEE-CIS the validation weeks are the period the policy "
         "thresholds were tuned on, so those numbers are optimistic. PaySim has almost no fraud labels (the live "
         "model declined every fraud payment), so meaningful runs use IEEE-CIS.", "",
         f"- As of {m['as_of']}; a payment is matured {m['maturity_hours']:g} hours after its event time; weeks with "
         f"fewer than {m['min_matured']} matured payments show counts only.",
         f"- Review queue limit: {_pct(m['review_limit'])}." if m["review_limit"] is not None
         else "- No review queue limit given.", "",
         "## Overall", "",
         f"- Payments {o['payments']:,}; matured {o['matured']:,}; excluded as unmatured {o['unmatured_excluded']:,}; "
         f"observed (APPROVE or REVIEW) {o['observed_payments']:,}; known fraud labels {o['known_fraud']:,}.",
         f"- Review share {_pct(o['review_share'], 2)}."]
    ob, orc, bias = o["observed"], o["oracle"], o["bias"]
    L += ["", "| metric | observed | oracle | bias (oracle - observed) |", "|---|---:|---:|---:|",
          f"| REVIEW precision | {_pct(ob['precision'])} | {_pct(orc['precision'])} | {_pct(bias['precision'])} |",
          f"| recall of REVIEW | {_pct(ob['recall'])} | {_pct(orc['recall_review'])} | {_pct(bias['recall'])} |",
          f"| recall of REVIEW + DECLINE | n/a | {_pct(orc['recall_flagged'])} | n/a |",
          f"| precision of REVIEW + DECLINE | n/a | {_pct(orc['precision_flagged'])} | n/a |",
          f"| expected cost per matured payment | {_num(ob['cost_per_payment'], 4)} | "
          f"{_num(orc['cost_per_payment'], 4)} | "
          f"{_num(None if bias['cost'] is None else bias['cost'] / max(o['matured'], 1), 4)} |"]
    cal = o["calibration"]
    L += ["", "## Calibration (all matured payments)", "",
          "| view | mean predicted | observed rate | gap | Brier | ECE |", "|---|---:|---:|---:|---:|---:|"]
    for name in ("observed", "oracle"):
        c, d = cal[name], cal[name].get("detail") or {}
        L.append(f"| {name} | {_pct(c['mean_predicted'], 3)} | {_pct(c['observed_rate'], 3)} | {_pct(c['gap'], 3)} | "
                 f"{_num(d.get('brier'), 5)} | {_num(d.get('ece'), 5)} |")
    L += ["", "The observed view leaves out declined payments (high scores, never labelled), so its mean predicted "
          "probability and fraud rate are lower than the oracle's.", "",
          "## By scoring week", "",
          "| week | period | payments | matured | excluded | review share | observed prec | oracle prec | "
          "observed recall | oracle recall (flagged) | observed cost/pay | oracle cost/pay | calib gap (oracle) |",
          "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for w in report["weeks"]:
        flag = " (over limit)" if w["over_limit"] else ""
        L.append(f"| {w['week_start']} | {'/'.join(w['periods'])} | {w['payments']:,} | {w['matured']:,} | "
                 f"{w['unmatured_excluded']:,} | {_pct(w['review_share'], 2)}{flag} | "
                 f"{_pct(w['observed']['precision'])} | {_pct(w['oracle']['precision'])} | "
                 f"{_pct(w['observed']['recall'])} | {_pct(w['oracle'].get('recall_flagged'))} | "
                 f"{_num(w['observed']['cost_per_payment'], 4)} | {_num(w['oracle']['cost_per_payment'], 4)} | "
                 f"{_pct(w['calibration']['oracle']['gap'], 3)} |")
    return "\n".join(L) + "\n"
