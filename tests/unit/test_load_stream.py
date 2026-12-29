from unittest.mock import Mock

import pytest

from loadtest.stream import RoutedProducer, compare, latency


def test_equal_counts_can_hide_loss():
    assert compare(["a", "b"], ["b", "c"]) == dict(missing=1, unexpected=1, duplicates=0, count=2, ok=False)
    assert compare({"a": 34.2, "b": 67.5}, ["b", "a"])["ok"]
    assert compare(["a", "b"], ["a", "a"])["duplicates"] == 1
    assert not compare(["a", "a"], ["a", "a"])["ok"]


def test_swapped_event_ids_fail():
    assert not compare([("a", 1), ("b", 2)], [("b", 1), ("a", 2)])["ok"]


def test_latency_nearest_rank():
    assert latency([])["p99"] is None
    assert latency(i/1000 for i in range(1, 101)) == {"p50": 50, "p95": 95, "p99": 99}


def test_isolated_relay():
    producer = Mock()
    routed = RoutedProducer(producer, "logical", "isolated")
    with pytest.raises(ValueError):
        routed.produce("unexpected")
    routed.produce("logical", value=b"data")
    producer.produce.assert_called_once_with("isolated", value=b"data")



def test_reconciliation_detects_unpublished_and_swapped_events():
    from loadtest.stream import reconcile

    engine = Mock()
    conn = Mock()
    from contextlib import nullcontext

    engine.connect.return_value = nullcontext(conn)
    rows = Mock()
    rows.scalars.return_value.all.return_value = ["a", "b"]
    outbox = Mock()
    outbox.all.return_value = [("1", {"transaction_id": "a"}, 1), ("2", {"transaction_id": "b"}, None)]
    conn.execute.side_effect = [rows, outbox]
    sent = {"a": 99.0, "b": 100.0}
    checks = reconcile(engine, "test", False, sent, sent.keys(), ["a", "b"], [("a", "2"), ("b", "1")])
    assert checks["stored"]["ok"] and checks["downstream"]["ok"]
    assert checks["published"]["missing"] == 1 and not checks["event_identity"]["ok"]



def test_summary_excludes_resource_stop(tmp_path):
    import json

    from loadtest.stream_summary import report

    path = tmp_path / "stream.json"
    path.write_text(json.dumps(dict(dataset="ieee", rate=25, seconds=60, tag="probe",
                                    stop="paging", complete=False, throughput=25)))
    row = report([path]).splitlines()[-1]
    assert row.endswith("paging |") and "Complete" not in row


def test_summary_rejects_residual_lag(tmp_path):
    import json

    from loadtest.stream_summary import report

    path = tmp_path / "stream.json"
    path.write_text(json.dumps(dict(dataset="ieee", rate=1, seconds=1, tag="probe", complete=True,
                                    checks={"broker": {"ok": True, "count": 1}},
                                    samples=[dict(score=[1], sink=[0], pending=0)])))
    with pytest.raises(ValueError, match="completion flag"):
        report([path])
