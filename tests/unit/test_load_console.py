from loadtest.console import analyze, p95


def test_nearest_rank():
    assert p95([]) is None
    assert p95([3, 2, 1]) == 3
    assert p95(list(range(20, 0, -1))) == 19


def test_rejected_resume_and_invalid_body_cannot_pass_with_fast_success():
    row = dict(
        users=2,
        rounds=[dict(admitted=2, elapsed_ms=[1, 2]), dict(admitted=1, rejected={"503": 1}, elapsed_ms=[1])],
        routes={"drift": dict(clients=2, status={"200": 1, "invalid": 1}, elapsed_ms=[9])},
    )
    analyze(row, {"drift_p95_ms": 10, "reconnect_p95_ms": 10})
    assert not row["all_admitted"]
    assert not row["rounds"][1]["met"]
    assert not row["routes"]["drift"]["met"]


def test_threshold_inclusive_and_slow_resume():
    row = dict(
        users=1,
        rounds=[dict(admitted=1, elapsed_ms=[1]), dict(admitted=1, elapsed_ms=[11])],
        routes={"drift": dict(clients=1, status={"200": 1}, elapsed_ms=[10])},
    )
    analyze(row, {"drift_p95_ms": 10, "reconnect_p95_ms": 10})
    assert row["all_admitted"]
    assert not row["rounds"][1]["met"]
    assert row["routes"]["drift"]["met"]
