"""Champion/challenger comparison and promotion (ADR 0018): the gates, the bootstrap, and the registry moves."""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path

import numpy as np
import pytest
import yaml

from riskstream.training import compare as cmp
from riskstream.training import retrain as rt

RULE = yaml.safe_load((Path(__file__).resolve().parents[2] / "configs" / "promotion.yaml").read_text(encoding="utf-8"))["ieee_cis"]


def _model(cost=100_000.0, ece=0.004, pr_auc=0.55, review=0.025, limit=0.03):
    return {"total_cost": cost, "ece": ece, "pr_auc": pr_auc, "rates": {"review": review}, "review_queue_limit": limit}


def _boot(lower):
    return {"lower_bound": lower}


def _gates(champion, challenger, lower=1000.0, same_fv=True, rule=RULE):
    return {g["name"]: g["passed"] for g in cmp.apply_gates(champion, challenger, _boot(lower), rule, same_fv)}


# ------------------------------------------------------------------------------------------- the rule

def test_a_clearly_better_challenger_passes_every_gate():
    g = _gates(_model(), _model(cost=95_000.0))
    assert g == dict.fromkeys(g, True) and len(g) == 6


def test_an_equal_challenger_is_rejected_on_cost():
    g = _gates(_model(), _model(cost=100_000.0), lower=-500.0)
    assert not g["cost_improvement"] and not g["cost_significance"]


def test_a_worse_challenger_is_rejected():
    g = _gates(_model(), _model(cost=104_000.0), lower=-9_000.0)
    assert not g["cost_improvement"] and not g["cost_significance"]


def test_a_small_cheaper_gain_below_one_percent_is_rejected():
    g = _gates(_model(), _model(cost=99_500.0), lower=300.0)           # 0.5% cheaper, interval above zero
    assert not g["cost_improvement"] and g["cost_significance"]


def test_a_gain_that_is_not_significant_is_rejected_even_when_large():
    g = _gates(_model(), _model(cost=95_000.0), lower=-10.0)           # 5% cheaper, interval includes zero
    assert g["cost_improvement"] and not g["cost_significance"]


@pytest.mark.parametrize("challenger, gate", [
    (_model(cost=95_000.0, review=0.0301), "review_queue_within_limit"),      # just over the limit
    (_model(cost=95_000.0, limit=None), "review_queue_within_limit"),         # a policy without a limit
    (_model(cost=95_000.0, ece=0.011), "calibration"),                         # above the absolute ceiling
    (_model(cost=95_000.0, ece=0.0065), "calibration"),                        # worse than champion by more than 0.002
    (_model(cost=95_000.0, pr_auc=0.544), "ranking"),                          # PR-AUC down more than 0.005
])
def test_each_guard_gate_fails_on_its_own(challenger, gate):
    g = _gates(_model(), challenger)
    assert g[gate] is False
    assert [k for k, v in g.items() if not v] == [gate]


def test_boundaries_are_inclusive():
    assert _gates(_model(), _model(cost=99_000.0))["cost_improvement"]                      # exactly 1%
    assert _gates(_model(), _model(cost=95_000.0, review=0.03))["review_queue_within_limit"]
    assert _gates(_model(), _model(cost=95_000.0, pr_auc=0.545))["ranking"]


def test_a_different_feature_version_fails_unless_the_rule_allows_it():
    assert _gates(_model(), _model(cost=95_000.0), same_fv=False)["feature_version"] is False
    relaxed = copy.deepcopy(RULE)
    relaxed["gates"]["features"]["same_feature_version"] = False
    assert _gates(_model(), _model(cost=95_000.0), same_fv=False, rule=relaxed)["feature_version"] is True


def test_the_rule_file_is_what_the_adr_says():
    g = RULE["gates"]
    assert (g["cost"]["min_relative_improvement"], g["cost"]["confidence"], g["cost"]["resamples"]) == (0.01, 0.95, 2000)
    assert (g["calibration"]["max_ece"], g["calibration"]["max_worse_than_champion"]) == (0.01, 0.002)
    assert g["ranking"]["max_pr_auc_drop"] == 0.005 and RULE["promotion"]["requires_approver"] is True
    assert RULE["window"] == {"min_days": 14, "min_fraud": 300}


# ------------------------------------------------------------------------------------------- the bootstrap

def test_bootstrap_of_a_constant_gain_has_that_gain_as_both_bounds():
    champ = np.full(30, 100.0)
    b = cmp.day_block_bootstrap(champ, champ - 10.0, resamples=500, seed=1, confidence=0.95)
    assert b["observed_difference"] == pytest.approx(300.0)
    assert b["lower_bound"] == pytest.approx(300.0) and b["upper_bound"] == pytest.approx(300.0)
    assert b["share_of_resamples_better"] == 1.0


def test_bootstrap_of_identical_costs_is_centred_on_zero_and_not_significant():
    rng = np.random.default_rng(0)
    a = rng.normal(100, 20, 30)
    b = cmp.day_block_bootstrap(a, a.copy(), resamples=500, seed=1, confidence=0.95)
    assert b["observed_difference"] == 0.0 and b["lower_bound"] == 0.0


def test_bootstrap_separates_a_noisy_small_gain_from_a_consistent_one():
    rng = np.random.default_rng(3)
    base = rng.normal(1000, 200, 30)
    noisy = base + rng.normal(-5, 150, 30)          # a gain of about 5 a day buried in day-to-day noise
    steady = base - 40 + rng.normal(0, 5, 30)       # a gain of 40 a day with little noise
    lo_noisy = cmp.day_block_bootstrap(base, noisy, resamples=2000, seed=2, confidence=0.95)["lower_bound"]
    lo_steady = cmp.day_block_bootstrap(base, steady, resamples=2000, seed=2, confidence=0.95)["lower_bound"]
    assert lo_noisy < 0 < lo_steady


def test_bootstrap_is_deterministic_and_checks_its_inputs():
    a, b = np.arange(20.0), np.arange(20.0)[::-1]
    one = cmp.day_block_bootstrap(a, b, resamples=300, seed=9, confidence=0.9)
    assert one == cmp.day_block_bootstrap(a, b, resamples=300, seed=9, confidence=0.9)
    with pytest.raises(cmp.ComparisonError):
        cmp.day_block_bootstrap(a, b[:5], resamples=10, seed=1, confidence=0.9)
    with pytest.raises(cmp.ComparisonError):
        cmp.day_block_bootstrap(np.array([]), np.array([]), resamples=10, seed=1, confidence=0.9)


# ------------------------------------------------------------------------------------------- the window

def test_window_starts_after_the_later_tuning_window_and_ends_at_the_last_matured_day():
    champ = {}                                    # no retrain block: the dataset's validation end (day 150)
    chal = {"training_window": {"val_last_day": 151}}
    w = cmp.plan_comparison_window(champ, chal, "ieee_cis", RULE, maturity_days=30, last_data_day=181, as_of_day=None)
    assert (w["first_day"], w["last_day"], w["as_of_day"]) == (152, 181, 212)


def test_a_champion_tuned_later_than_the_challenger_moves_the_window_start():
    champ = {"training_window": {"val_last_day": 160}}
    chal = {"training_window": {"val_last_day": 151}}
    assert cmp.plan_comparison_window(champ, chal, "ieee_cis", RULE, maturity_days=30, last_data_day=181,
                                      as_of_day=212)["first_day"] == 161


def test_an_early_clock_leaves_unmatured_days_out_and_too_few_days_refuses():
    chal = {"training_window": {"val_last_day": 151}}
    w = cmp.plan_comparison_window({}, chal, "ieee_cis", RULE, maturity_days=30, last_data_day=181, as_of_day=200)
    assert w["last_day"] == 169                                          # day 169 + 1 + 30 <= 200
    with pytest.raises(cmp.ComparisonError, match="shorter than"):
        cmp.plan_comparison_window({}, chal, "ieee_cis", RULE, maturity_days=30, last_data_day=181, as_of_day=190)


# ------------------------------------------------------------------------------------------- end to end

@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """Two retrained bundles on a tiny IEEE-like dataset, their policies, an MLflow store and a SQLite database."""
    import riskstream.training.pipeline as tp
    import riskstream.training.policy as pol
    from riskstream.features import ieee_cis as feats
    from riskstream.features import offline
    from riskstream.monitoring import performance_sources as psrc
    from riskstream.storage.admin import upgrade
    from tests.unit.test_ieee_cis import _tiny_splits

    tmp = tmp_path_factory.mktemp("compare")
    mp = pytest.MonkeyPatch()
    _tiny_splits(tmp)
    fdir = tmp / "features"
    feats.run_build_features(splits_dir=tmp / "splits", out_dir=fdir)
    registry = feats.IEEERegistry.load(fdir)
    for mod in (rt, pol):
        mp.setattr(mod, "registry_for", lambda dataset: registry)
        mp.setattr(mod, "PROJECT_ROOT", tmp)
    for mod in (tp, cmp, psrc):
        mp.setattr(mod, "PROJECT_ROOT", tmp)
    mp.setattr(offline, "registry_for", lambda dataset: registry)
    mp.setattr(rt, "features_dir", lambda dataset: fdir)
    mp.setattr(tp, "features_dir", lambda dataset: fdir)
    mlflow_uri = f"sqlite:///{(tmp / 'mlflow.db').as_posix()}"
    mp.setenv("MLFLOW_TRACKING_URI", mlflow_uri)
    tp.get_settings.cache_clear()

    seed_dir = tmp / "models" / "candidates" / "seed-ieee_cis-lightgbm"
    seed_dir.mkdir(parents=True)
    (seed_dir / "metadata.json").write_text(json.dumps({"model_name": "lightgbm", "model_version": "seed-ieee_cis-lightgbm"}))
    cfg = rt.retrain_config("ieee_cis") | {"model": None, "min_fit_fraud": 5, "min_val_fraud": 3}
    first, last = rt.data_day_range("ieee_cis")
    out = {}
    for role, as_of in (("champion", 34), ("challenger", 50)):
        plan = rt.plan_window(as_of, maturity_days=2, val_days=8, first_day=first, last_data_day=last)
        fit = rt.fit_challenger("ieee_cis", plan, seed_dir, cfg, n_trials=1)
        policy = rt.tune_challenger_policy("ieee_cis", Path(fit["bundle"]), plan)
        out[role] = {"fit": fit, "policy": policy, "dir": Path(fit["bundle"])}
        time.sleep(1.2)                                     # bundle versions are timestamped to the second

    rule = copy.deepcopy(RULE)
    rule["window"] = {"min_days": 3, "min_fraud": 5}
    rule["gates"]["cost"]["resamples"] = 200
    rule_path = tmp / "promotion_test.yaml"
    rule_path.write_text(yaml.safe_dump({"ieee_cis": rule}))
    db = f"sqlite:///{(tmp / 'api.db').as_posix()}"
    upgrade(db)
    yield {"tmp": tmp, "cfg": cfg, "rule_path": rule_path, "db": db, **out}
    tp.get_settings.cache_clear()
    mp.undo()


def _compare(env):
    return cmp.compare("ieee_cis", env["champion"]["dir"], env["challenger"]["dir"], as_of_day=None,
                       rule_path=env["rule_path"], maturity_days=2)


@pytest.fixture
def session(env):
    from riskstream.config import AppConfig
    from riskstream.storage.database import create_db_engine, session_factory

    engine = create_db_engine(env["db"], AppConfig.load())
    with session_factory(engine)() as s:
        yield s
    engine.dispose()


@pytest.mark.slow
def test_compare_scores_both_models_on_days_after_both_tuning_windows(env):
    r = _compare(env)
    tw = [json.loads((env[k]["dir"] / "metadata.json").read_text())["training_window"] for k in ("champion", "challenger")]
    assert r["window"]["first_day"] == max(t["val_last_day"] for t in tw) + 1
    assert r["window"]["first_day"] > tw[0]["val_last_day"] and r["window"]["first_day"] > tw[1]["val_last_day"]
    assert r["window"]["fraud"] >= 5 and r["window"]["days"] == r["window"]["last_day"] - r["window"]["first_day"] + 1
    assert {g["name"] for g in r["gates"]} == {"cost_improvement", "cost_significance", "review_queue_within_limit",
                                                "calibration", "ranking", "feature_version"}
    assert r["passed"] == all(g["passed"] for g in r["gates"]) and r["decision"] in ("promotable", "rejected")
    assert r["passed"] == (not r["failed_gates"])
    assert r["champion"]["model_version"] != r["challenger"]["model_version"]
    assert "_per_day_cost" not in r["champion"]
    assert len(r["rule_sha256_16"]) == 16
    md = cmp.render_report(r)
    assert "## Gates" in md and r["decision"].upper() in md


@pytest.mark.slow
def test_compare_refuses_the_same_model_and_too_little_data(env):
    with pytest.raises(cmp.ComparisonError, match="same model"):
        cmp.compare("ieee_cis", env["champion"]["dir"], env["champion"]["dir"], rule_path=env["rule_path"], maturity_days=2)
    with pytest.raises(cmp.ComparisonError, match="shorter than"):
        cmp.compare("ieee_cis", env["champion"]["dir"], env["challenger"]["dir"], as_of_day=52,
                    rule_path=env["rule_path"], maturity_days=2)


@pytest.mark.slow
def test_every_evaluation_is_recorded_and_a_failed_one_cannot_promote(env, session):
    from sqlalchemy import select

    from riskstream.storage.models import AuditEventRow, ModelEvaluationRow

    r = _compare(env)
    r["passed"], r["decision"], r["failed_gates"] = False, "rejected", ["cost_improvement"]
    eid = cmp.record_evaluation(session, r)
    session.commit()
    row = session.get(ModelEvaluationRow, eid)
    assert row.passed is False and row.challenger_version == r["challenger"]["model_version"]
    assert row.result["rule_sha256_16"] == r["rule_sha256_16"] and "gates" in row.result
    assert session.execute(select(AuditEventRow).where(AuditEventRow.event_type == "model_evaluated")).scalars().first()
    if cmp.current_champion("ieee_cis") is None:
        with pytest.raises(cmp.ComparisonError, match="No champion is registered"):
            cmp.promote(session, "ieee_cis", env["challenger"]["dir"], "alice")
    cmp.register_champion("ieee_cis", env["champion"]["dir"])
    rt.register_challenger(env["challenger"]["fit"], env["challenger"]["policy"]["policy"], env["cfg"])
    with pytest.raises(cmp.ComparisonError, match="did not pass"):
        cmp.promote(session, "ieee_cis", env["challenger"]["dir"], "alice")


@pytest.mark.slow
def test_promotion_refusals_and_the_successful_promotion(env, session):
    from sqlalchemy import select

    from riskstream.storage.models import AuditEventRow

    name = RULE["registry_model_name"]
    ch_dir, ch_version = env["challenger"]["dir"], env["challenger"]["fit"]["version"]
    champ_version = env["champion"]["fit"]["version"]
    cmp.register_champion("ieee_cis", env["champion"]["dir"])                 # idempotent for the same bundle
    again = cmp.register_champion("ieee_cis", env["champion"]["dir"])
    assert again["already_registered"] is True
    client = cmp._client()                                                    # noqa: SLF001

    with pytest.raises(cmp.ComparisonError, match="named approver"):
        cmp.promote(session, "ieee_cis", ch_dir, "  ")
    rt.register_challenger(env["challenger"]["fit"], env["challenger"]["policy"]["policy"], env["cfg"])
    with pytest.raises(cmp.ComparisonError, match="No evaluation"):
        cmp.promote(session, "ieee_cis", ch_dir, "alice", evaluation_id=999_999)

    # an evaluation that passed, but against some other champion, is stale
    stale = _compare(env)
    stale["passed"], stale["failed_gates"], stale["decision"] = True, [], "promotable"
    stale["champion"] = {**stale["champion"], "model_version": "some-other-champion"}
    sid = cmp.record_evaluation(session, stale)
    session.commit()
    with pytest.raises(cmp.ComparisonError, match="registered champion is"):
        cmp.promote(session, "ieee_cis", ch_dir, "alice", evaluation_id=sid)

    good = _compare(env)
    good["passed"], good["failed_gates"], good["decision"] = True, [], "promotable"
    gid = cmp.record_evaluation(session, good)
    session.commit()
    original_policy = json.loads(Path(env["challenger"]["policy"]["policy"]).read_text())
    assert original_policy["approval"]["status"] == "unapproved"

    rec = cmp.promote(session, "ieee_cis", ch_dir, "alice", evaluation_id=gid)
    session.commit()

    champ_now = client.get_model_version_by_alias(name, "champion")
    prev = client.get_model_version_by_alias(name, "previous-champion")
    assert (champ_now.tags or {})["model_version"] == ch_version and (prev.tags or {})["model_version"] == champ_version
    assert rec["serving_changed"] is False and rec["approved_by"] == "alice" and rec["evaluation_id"] == gid
    from mlflow.exceptions import MlflowException
    with pytest.raises(MlflowException):                                      # the challenger alias is gone
        client.get_model_version_by_alias(name, "challenger")
    approved = json.loads(Path(rec["approved_policy"]).read_text())
    assert approved["approval"]["status"] == "approved" and approved["approval"]["approved_by"] == "alice"
    assert approved["thresholds"] == original_policy["thresholds"]
    assert json.loads(Path(env["challenger"]["policy"]["policy"]).read_text())["approval"]["status"] == "unapproved"
    audit = session.execute(select(AuditEventRow).where(AuditEventRow.event_type == "model_promoted")).scalars().all()
    assert len(audit) == 1 and audit[0].actor == "alice" and audit[0].details["previous_champion"] == champ_version
    assert next((env["tmp"] / "models" / "promotions").glob("*.json")).exists()

    with pytest.raises(cmp.ComparisonError, match="already the champion"):
        cmp.promote(session, "ieee_cis", ch_dir, "alice", evaluation_id=gid)
