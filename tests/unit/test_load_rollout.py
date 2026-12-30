import pytest

from loadtest.rollout import compare, routed, supplemental


def test_paired_differences_keep_payment_order():
    stats = compare([10, 50, 20], [20, 15, 35])
    assert stats["paired_ms"]["p50_ms"] == 10
    assert stats["paired_ms"]["p95_ms"] == 15
    assert stats["p95_delta_ms"] == -15


@pytest.mark.parametrize("before,after", [([], []), ([1], [1, 2])])
def test_invalid_comparison(before, after):
    with pytest.raises(RuntimeError, match="Mismatched cohorts"):
        compare(before, after)


@pytest.mark.parametrize("percent", [1, 5, 25])
def test_gate_traffic_is_separate_and_uses_real_routing(percent):
    cohort = [dict(scenario_id=f"canary_{percent}", transaction_id=f"ieee_{i}") for i in range(100)]
    needed = 100 - sum(routed(row, percent) for row in cohort)
    extra = list(supplemental(cohort, percent, needed))
    assert len(extra) == needed
    assert len({row["scenario_id"] for row in extra}) == needed
    assert all(routed(row, percent) and row["scenario_id"].startswith("fill_") for row in extra)
    assert all(row["scenario_id"] == f"canary_{percent}" for row in cohort)
    assert list(supplemental(cohort, percent, 0)) == []


@pytest.mark.parametrize("percent,count", [(0, 1), (100, 1), (5, -1), (25, 2)])
def test_invalid_gate_requests(percent, count):
    with pytest.raises(RuntimeError, match="Invalid supplemental"):
        list(supplemental([{"transaction_id": "item"}], percent, count))
