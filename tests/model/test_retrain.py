"""Retraining on a matured window: window arithmetic, no unmatured data, and the whole flow on a tiny dataset."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from riskstream.training import retrain as rt

DAY = 86_400


def _table(rows: list[tuple[int, int, str]]) -> pl.DataFrame:
    """(day, is_fraud, id) -> a minimal feature table (event_time_s uses the IEEE offset of one day)."""
    return pl.DataFrame({"transaction_id": [r[2] for r in rows], "event_time_s": [DAY + r[0] * DAY + 60 for r in rows],
                         "amount": [10.0] * len(rows), "is_fraud": [r[1] for r in rows],
                         "f1": [float(i) for i in range(len(rows))]},
                        schema={"transaction_id": pl.String, "event_time_s": pl.Int64, "amount": pl.Float64,
                                "is_fraud": pl.Int8, "f1": pl.Float32})


# --------------------------------------------------------------------------------------- window arithmetic

def test_plan_window_uses_only_matured_days():
    p = rt.plan_window(182, maturity_days=30, val_days=30, first_day=0, last_data_day=181)
    assert (p.last_matured_day, p.val_first_day, p.val_last_day, p.fit_first_day, p.fit_last_day) == (151, 122, 151, 0, 121)


def test_matured_boundary_is_exact():
    # day d is matured when d + 1 + maturity <= as_of: day 151 at as_of 182, not day 152
    assert rt.plan_window(182, maturity_days=30, val_days=10).last_matured_day == 151
    assert rt.plan_window(181, maturity_days=30, val_days=10).last_matured_day == 150
    assert rt.plan_window(183, maturity_days=30, val_days=10).last_matured_day == 152


def test_last_matured_day_is_clamped_to_the_data():
    assert rt.plan_window(400, maturity_days=30, val_days=30, last_data_day=181).last_matured_day == 181


def test_train_days_keeps_only_the_most_recent_fit_days():
    p = rt.plan_window(182, maturity_days=30, val_days=30, train_days=40, first_day=0)
    assert (p.fit_first_day, p.fit_last_day) == (82, 121)
    assert rt.plan_window(182, maturity_days=30, val_days=30, train_days=500).fit_first_day == 0


def test_a_clock_too_early_leaves_no_fitting_window():
    with pytest.raises(rt.RetrainError, match="no room"):
        rt.plan_window(40, maturity_days=30, val_days=30)
    with pytest.raises(rt.RetrainError):
        rt.plan_window(100, maturity_days=30, val_days=0)


# --------------------------------------------------------------------------------------- data selection

@pytest.fixture
def tables(tmp_path, monkeypatch):
    rows = [(d, int((d * 7 + i) % 5 == 0), f"d{d}-{i}") for d in range(0, 30) for i in range(40)]
    df = _table(rows)
    d = tmp_path / "features"
    d.mkdir()
    for name, lo, hi in (("train", 0, 19), ("val", 20, 24), ("test", 25, 29)):
        df.filter(((pl.col("event_time_s") - DAY) // DAY).is_between(lo, hi)).write_parquet(d / f"{name}.parquet")
    monkeypatch.setattr(rt, "features_dir", lambda dataset: d)
    return df


def test_day_range_covers_all_three_tables(tables):
    assert rt.data_day_range("ieee_cis") == (0, 29)


def test_windows_read_only_their_matured_days_across_split_files(tables):
    plan = rt.plan_window(26, maturity_days=2, val_days=5, first_day=0)          # last matured day 23
    val = rt.load_window("ieee_cis", plan, ["f1"], part="val")
    fit = rt.load_window("ieee_cis", plan, ["f1"], part="fit")
    days = lambda f: set(((f["event_time_s"] - DAY) // DAY).to_list())          # noqa: E731
    assert days(val) == set(range(19, 24)) and max(days(fit)) == 18
    assert max(days(val)) <= plan.last_matured_day                                # val spans two files; none after 23
    assert len(val) == 5 * 40                                                      # validation keeps every row


def test_fit_keeps_all_fraud_and_a_deterministic_share_of_negatives(tables):
    plan = rt.plan_window(26, maturity_days=2, val_days=5, first_day=0)
    a = rt.load_window("ieee_cis", plan, ["f1"], part="fit")
    b = rt.load_window("ieee_cis", plan, ["f1"], part="fit")
    assert a["transaction_id"].to_list() == b["transaction_id"].to_list()
    full = tables.with_columns(((pl.col("event_time_s") - DAY) // DAY).alias("day")).filter(pl.col("day") <= 18)
    assert int(a["is_fraud"].sum()) == int(full["is_fraud"].sum())                 # every fraud case kept
    neg_a, neg_full = int((a["is_fraud"] == 0).sum()), int((full["is_fraud"] == 0).sum())
    assert 0 < neg_a < neg_full
    assert neg_a / neg_full == pytest.approx(0.25, abs=0.08)


def test_unmatured_fraud_never_enters_either_window(tables):
    plan = rt.plan_window(26, maturity_days=2, val_days=5, first_day=0)
    late_fraud = set(tables.filter(((pl.col("event_time_s") - DAY) // DAY) > 23).filter(pl.col("is_fraud") == 1)["transaction_id"])
    assert late_fraud
    used = set(rt.load_window("ieee_cis", plan, [], part="fit")["transaction_id"]) | \
        set(rt.load_window("ieee_cis", plan, [], part="val")["transaction_id"])
    assert not used & late_fraud


def test_check_window_fails_on_too_little_fraud_and_on_unmatured_data(tables):
    plan = rt.plan_window(26, maturity_days=2, val_days=5, first_day=0)
    fit, val = rt.load_window("ieee_cis", plan, [], part="fit"), rt.load_window("ieee_cis", plan, [], part="val")
    ok = {"min_fit_fraud": 1, "min_val_fraud": 1}
    assert rt.check_window(plan, fit, val, ok)["val_rows"] == len(val)
    with pytest.raises(rt.RetrainError, match="fitting window"):
        rt.check_window(plan, fit, val, {"min_fit_fraud": 10**6, "min_val_fraud": 1})
    with pytest.raises(rt.RetrainError, match="validation window"):
        rt.check_window(plan, fit, val, {"min_fit_fraud": 1, "min_val_fraud": 10**6})
    later = rt.load_window("ieee_cis", rt.plan_window(31, maturity_days=2, val_days=5), [], part="val")   # days 24-28
    with pytest.raises(rt.RetrainError, match="Unmatured"):
        rt.check_window(plan, fit, later, ok)


# --------------------------------------------------------------------------------------- the whole thing

@pytest.mark.slow
def test_retrain_end_to_end_on_a_tiny_dataset(tmp_path, monkeypatch):
    import riskstream.training.pipeline as tp
    import riskstream.training.policy as pol
    from riskstream.features import ieee_cis as feats
    from tests.unit.test_ieee_cis import _tiny_splits

    _tiny_splits(tmp_path)
    fdir = tmp_path / "features"
    feats.run_build_features(splits_dir=tmp_path / "splits", out_dir=fdir)
    registry = feats.IEEERegistry.load(fdir)
    for mod in (rt, pol):
        monkeypatch.setattr(mod, "registry_for", lambda dataset: registry)
        monkeypatch.setattr(mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(tp, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(rt, "features_dir", lambda dataset: fdir)
    monkeypatch.setattr(tp, "features_dir", lambda dataset: fdir)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    tp.get_settings.cache_clear()
    # a champion bundle directory is only read for its metadata
    champ = tmp_path / "models" / "candidates" / "champ-ieee_cis-lightgbm"
    champ.mkdir(parents=True)
    (champ / "metadata.json").write_text(json.dumps({"model_name": "lightgbm", "model_version": "champ-ieee_cis-lightgbm"}))

    cfg = rt.retrain_config("ieee_cis") | {"model": None, "min_fit_fraud": 5, "min_val_fraud": 3}
    try:
        first, last = rt.data_day_range("ieee_cis")
        plan = rt.plan_window(last, maturity_days=2, val_days=8, first_day=first, last_data_day=last)
        fit = rt.fit_challenger("ieee_cis", plan, champ, cfg, n_trials=1)
        policy = rt.tune_challenger_policy("ieee_cis", Path(fit["bundle"]), plan)
        reg = rt.register_challenger(fit, policy["policy"], cfg)
        reg2 = rt.register_challenger(fit, policy["policy"], cfg)
        report = rt.write_report({"dataset": "ieee_cis", "window": plan.asdict(), "fit": fit, "policy": policy, "registry": reg})
    finally:
        tp.get_settings.cache_clear()

    bundle = Path(fit["bundle"])
    assert bundle.parent == tmp_path / "models" / "challengers"                       # never under candidates
    assert [p.name for p in (tmp_path / "models" / "candidates").iterdir()] == ["champ-ieee_cis-lightgbm"]
    meta = json.loads((bundle / "metadata.json").read_text())
    assert meta["role"] == "challenger" and meta["champion_version"] == "champ-ieee_cis-lightgbm"
    assert meta["model_name"] == "lightgbm" and "test" not in meta["metrics"]
    assert meta["training_window"]["val_last_day"] == plan.last_matured_day
    pj = json.loads(Path(policy["policy"]).read_text())
    assert pj["test"] is None and pj["approval"]["status"] == "unapproved"
    assert pj["tuned_on"]["split"].startswith("retrain validation days")
    assert policy["test_rates"] is None
    assert reg["alias"] == "challenger" and reg2["version"] == reg["version"] + 1     # a new version each run
    from mlflow import MlflowClient
    c = MlflowClient(tracking_uri=f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    assert int(c.get_model_version_by_alias(reg["name"], "challenger").version) == reg2["version"]
    md = report.read_text()
    assert "Not a promotion" in md and "original test split" in md


@pytest.mark.slow
def test_flow_stops_at_the_first_failed_step_and_runs_nothing_after_it(tables, monkeypatch):
    """Runs the real Prefect flow (ephemeral, no server). A clock too early for any fitting window fails in the
    first task, so nothing is fitted, registered or written."""
    from riskstream.flows import retrain as flow_mod

    called: list[str] = []
    for fn in ("fit_challenger", "tune_challenger_policy", "register_challenger", "write_report"):
        monkeypatch.setattr(rt, fn, lambda *a, _n=fn, **k: called.append(_n))
    with pytest.raises(rt.RetrainError, match="no room"):
        flow_mod.retrain_flow(dataset="ieee_cis", as_of_day=5)
    assert called == []
