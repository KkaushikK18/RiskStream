"""Data and score drift: how far recent traffic is from a reference window (Phase 7 part 3).

Pure functions on numpy/polars, no I/O, so every number can be tested against a known shift.

Rules, fixed before any real run (ADR 0016):

* **PSI** (population stability index) per feature. Bins come from the *reference*: up to ``N_BINS`` quantile bins
  for continuous columns, one bin per value for columns with at most ``N_BINS`` distinct values, plus a null bin and
  an "other" bin for values never seen in the reference. Proportions are floored at ``EPS`` so empty bins do not give
  infinity. ``PSI >= 0.25`` is *drifted*, ``0.10 <= PSI < 0.25`` is *moderate* (the usual industry bands).
* **KS** (two-sample Kolmogorov-Smirnov statistic) is reported next to PSI as a second opinion and is not used for
  the flag: with tens of thousands of rows its p-value is tiny for any difference.
* A window with fewer than ``MIN_WINDOW_ROWS`` rows is not evaluated (numbers would be noise).
* The score is checked the same way (PSI on the model probability). The decision mix and the fraud rate are
  reported with their change.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import polars as pl

N_BINS = 10
EPS = 1e-4
PSI_MODERATE = 0.10
PSI_DRIFTED = 0.25
MIN_WINDOW_ROWS = 500
FRAUD_RATE_Z = 3.0


def _clean(values: np.ndarray) -> tuple[np.ndarray, int]:
    """Finite values and the count of nulls/NaN/inf (all treated as 'missing')."""
    v = np.asarray(values, dtype=np.float64)
    ok = np.isfinite(v)
    return v[ok], int((~ok).sum())


def make_bins(ref: np.ndarray) -> dict[str, Any] | None:
    """Bin definition from the reference column, or None when the reference has no finite value."""
    v, _ = _clean(ref)
    if v.size == 0:
        return None
    uniq = np.unique(v)
    if uniq.size <= N_BINS:
        return {"kind": "values", "values": uniq}
    edges = np.unique(np.quantile(v, np.linspace(0, 1, N_BINS + 1)[1:-1]))
    return {"kind": "quantile", "edges": edges}


def _proportions(values: np.ndarray, bins: dict[str, Any]) -> np.ndarray:
    v, missing = _clean(values)
    n = v.size + missing
    if bins["kind"] == "values":
        known = bins["values"]
        idx = np.searchsorted(known, v)
        hit = (idx < known.size) & (known[np.minimum(idx, known.size - 1)] == v)
        counts = np.bincount(idx[hit], minlength=known.size).astype(np.float64)
        other = float((~hit).sum())
        parts = np.concatenate([counts, [other, float(missing)]])
    else:
        idx = np.searchsorted(bins["edges"], v, side="right")
        counts = np.bincount(idx, minlength=bins["edges"].size + 1).astype(np.float64)
        parts = np.concatenate([counts, [float(missing)]])
    return parts / max(n, 1)


def psi(ref: np.ndarray, cur: np.ndarray, bins: dict[str, Any] | None = None) -> float | None:
    """Population stability index of ``cur`` against ``ref``; None when the reference is empty or all missing."""
    bins = bins if bins is not None else make_bins(ref)
    if bins is None or len(cur) == 0:
        return None
    p = np.maximum(_proportions(ref, bins), EPS)
    q = np.maximum(_proportions(cur, bins), EPS)
    return float(np.sum((q - p) * np.log(q / p)))


def ks_statistic(ref: np.ndarray, cur: np.ndarray) -> float | None:
    """Two-sample KS statistic on the finite values (None if either side has none)."""
    from scipy.stats import ks_2samp

    a, _ = _clean(ref)
    b, _ = _clean(cur)
    if a.size == 0 or b.size == 0:
        return None
    # Only the empirical distance is reported. Skip exact p-value computation for tied data.
    return float(ks_2samp(a, b, method="asymp").statistic)


def status(value: float | None) -> str:
    if value is None:
        return "not_evaluated"
    if value >= PSI_DRIFTED:
        return "drifted"
    return "moderate" if value >= PSI_MODERATE else "stable"


def feature_drift(ref: pl.DataFrame, cur: pl.DataFrame, features: list[str]) -> list[dict[str, Any]]:
    """PSI, KS and status per feature, most drifted first. Bins are built once per feature from ``ref``."""
    rows = []
    for name in features:
        r = ref[name].cast(pl.Float64).to_numpy()
        c = cur[name].cast(pl.Float64).to_numpy()
        bins = make_bins(r)
        value = psi(r, c, bins)
        rows.append({"feature": name, "psi": value, "ks": ks_statistic(r, c) if bins is not None else None,
                     "status": status(value), "ref_missing": float(np.mean(~np.isfinite(r))) if r.size else None,
                     "cur_missing": float(np.mean(~np.isfinite(c))) if c.size else None})
    rows.sort(key=lambda x: -1.0 if x["psi"] is None else x["psi"], reverse=True)
    return rows


def two_proportion_z(p_ref: float, n_ref: int, p_cur: float, n_cur: int) -> float | None:
    """z for the difference of two proportions (pooled); None when it cannot be computed."""
    if n_ref == 0 or n_cur == 0:
        return None
    pooled = (p_ref * n_ref + p_cur * n_cur) / (n_ref + n_cur)
    var = pooled * (1 - pooled) * (1 / n_ref + 1 / n_cur)
    if var <= 0:
        return None
    return (p_cur - p_ref) / math.sqrt(var)


def window_report(ref: dict[str, Any], cur: dict[str, Any], features: list[str], *,
                  top: int = 15) -> dict[str, Any]:
    """Compare one current window with the reference.

    ``ref`` and ``cur`` are dicts with ``features`` (DataFrame), ``probability`` (array), ``decision`` (array of
    names) and optionally ``is_fraud`` (bool array, dataset truth in simulation, matured labels in production).
    """
    n = len(cur["probability"])
    base: dict[str, Any] = {"rows": n, "evaluated": n >= MIN_WINDOW_ROWS}
    if n < MIN_WINDOW_ROWS:
        return base | {"reason": f"fewer than {MIN_WINDOW_ROWS} rows"}
    feats = feature_drift(ref["features"], cur["features"], features)
    evaluated = [f for f in feats if f["psi"] is not None]
    drifted = [f for f in evaluated if f["status"] == "drifted"]
    score = psi(ref["probability"], cur["probability"])
    mix = {}
    for d in ("APPROVE", "REVIEW", "DECLINE"):
        a = float(np.mean(ref["decision"] == d))
        b = float(np.mean(cur["decision"] == d))
        mix[d] = {"reference": a, "current": b, "change": b - a}
    out = base | {
        "features_evaluated": len(evaluated), "features_drifted": len(drifted),
        "features_moderate": sum(1 for f in evaluated if f["status"] == "moderate"),
        "drifted_share": len(drifted) / len(evaluated) if evaluated else None,
        "max_psi": evaluated[0]["psi"] if evaluated else None,
        "top_features": feats[:top],
        "score": {"psi": score, "status": status(score), "ks": ks_statistic(ref["probability"], cur["probability"]),
                  "mean_reference": float(np.mean(ref["probability"])), "mean_current": float(np.mean(cur["probability"]))},
        "decision_mix": mix,
    }
    if ref.get("is_fraud") is not None and cur.get("is_fraud") is not None:
        pr, pc = float(np.mean(ref["is_fraud"])), float(np.mean(cur["is_fraud"]))
        z = two_proportion_z(pr, len(ref["is_fraud"]), pc, n)
        out["fraud_rate"] = {"reference": pr, "current": pc, "z": z, "shifted": z is not None and abs(z) >= FRAUD_RATE_Z}
    return out


def inject_shift(df: pl.DataFrame, columns: list[str], *, shift_sd: float, seed: int = 0) -> pl.DataFrame:
    """Test helper: add ``shift_sd`` reference standard deviations to ``columns`` (a known, controlled drift)."""
    sd = {c: float(df[c].cast(pl.Float64).std() or 1.0) for c in columns}
    return df.with_columns([(pl.col(c).cast(pl.Float64) + shift_sd * sd[c]).alias(c) for c in columns])


def _pct(x: float | None) -> str:
    return "-" if x is None else f"{100 * x:.1f}%"


def render_markdown(report: dict[str, Any], title: str) -> str:
    """Readable report: one row per window, then the most drifted features of the newest window."""
    m = report["meta"]
    c = report["control_same_distribution"]
    lines = [f"# {title}", "",
             f"Model `{m.get('model_version')}`, {m.get('n_features')} features, reference = {m.get('reference_rows')} "
             f"training rows. Score and decision reference = baseline days {m['baseline_days'][0]}-{m['baseline_days'][1]} "
             f"({m.get('baseline_rows')} rows). Windows of {m['window_days']} days.", "",
             f"Flag rule (fixed in advance): feature **drifted** when PSI >= {m['psi_drifted']}, moderate from "
             f"{m['psi_moderate']}. Windows under {MIN_WINDOW_ROWS} rows are not evaluated.", "",
             f"**Control** (two random halves of the training sample): {c['drifted']} of {c['features']} features "
             f"flagged, largest PSI {c['max_psi']:.4f}.", "",
             "| Window | Rows | Features drifted | Max PSI | Score PSI | REVIEW share (change) | Fraud rate (z) |",
             "|---|---|---|---|---|---|---|"]
    for w in report["windows"]:
        if not w.get("evaluated"):
            lines.append(f"| {w['label']} | {w['rows']} | not evaluated | | | | |")
            continue
        if w.get("partial"):
            w = {**w, "label": w["label"] + " (partial week)"}
        fr = w.get("fraud_rate") or {}
        rv = w["decision_mix"]["REVIEW"]
        lines.append(
            f"| {w['label']} | {w['rows']} | {w['features_drifted']}/{w['features_evaluated']} ({_pct(w['drifted_share'])}) "
            f"| {w['max_psi']:.2f} | {w['score']['psi']:.3f} ({w['score']['status']}) "
            f"| {_pct(rv['current'])} ({100 * rv['change']:+.2f} pts) "
            f"| {_pct(fr.get('current'))} (z {fr['z']:.1f}) |" if fr.get("z") is not None else
            f"| {w['label']} | {w['rows']} | {w['features_drifted']}/{w['features_evaluated']} | {w['max_psi']:.2f} "
            f"| {w['score']['psi']:.3f} | {_pct(rv['current'])} | - |")
    last = next((w for w in reversed(report["windows"]) if w.get("evaluated")), None)
    if last:
        lines += ["", f"## Most drifted features, {last['label']}", "", "| Feature | PSI | KS | Status |", "|---|---|---|---|"]
        lines += [f"| {f['feature']} | {f['psi']:.3f} | {f['ks']:.3f} | {f['status']} |"
                  for f in last["top_features"] if f["psi"] is not None]
    lines += ["", "Simulated data caveat: the fraud rate uses the dataset's truth; in production it would use matured "
              "labels (see the performance report)."]
    return "\n".join(lines) + "\n"
