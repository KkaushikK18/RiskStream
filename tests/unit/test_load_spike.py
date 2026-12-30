from loadtest.environment import load_config
from loadtest.spike import plan_for
from loadtest.spike_summary import cohort, integrity


def test_full_plan_uses_fresh_test_period_payments():
    plan = plan_for(load_config(), False)
    assert [rate for _, rate, _ in plan["steps"]] == [5, 5, 100, 5]
    assert sum(r * s for _, r, s in plan["steps"]) == 65100


def test_integrity_requires_exact_sets_and_counts():
    assert integrity(["a", "b"], ["b", "a"], ["a", "b"])["ok"]
    for invalid in ([], ["a", "a"], ["b", "c"], ["a", "b", "b"]):
        assert not integrity(["a", "b"], invalid, ["a", "b"])["ok"]
        assert not integrity(["a", "b"], ["a", "b"], invalid)["ok"]
    assert not integrity(["a", "a"], ["a", "a"], ["a", "a"])["ok"]
    assert not integrity([], [], [])["ok"]


def test_spillover_and_boundary_are_assigned_by_schedule():
    rows = [(0, 0.1, 1300, "201", "a"), (1, 1, 20, "201", "b")]
    plan = plan_for(load_config(), True)
    first = cohort(rows, 0, 1, 1, plan)
    assert first["statuses"] == {"201": 1} and not first["pass"]
    assert cohort(rows, 1, 2, 1, plan)["pass"]


def test_unsent_separate_from_rejected_and_truncation():
    rows = [(0, 0, 0, "unsent", "a"), (0.5, 0.5, 20, "503", "b")]
    plan = plan_for(load_config(), True)
    stats = cohort(rows, 0, 1, 2, plan)
    assert stats["complete"] and not stats["pass"] and stats["sent"] == 1
    assert stats["errors"] == {"unsent": 1, "503": 1}
    partial = cohort(rows, 0, 2, 2, plan)
    assert not partial["complete"] and partial["throughput_rps"] is None


def test_unconfirmed_writes_are_classified_by_client_result():
    from loadtest.spike_summary import reconciliation

    rows = [(0, 0, 1, "201", "a"), (1, 1, 1, "503", "b"), (2, 2, 1, "ConnectionError", "c")]
    result = reconciliation(rows, ["a", "c", "d"], ["a", "b"])
    assert result["prediction"]["unacknowledged_by_status"] == {"ConnectionError": 1, "unlogged": 1}
    assert result["outbox"]["unacknowledged_by_status"] == {"503": 1}
    assert result["prediction_outbox_mismatch"] == 3
    assert not result["ok"]
