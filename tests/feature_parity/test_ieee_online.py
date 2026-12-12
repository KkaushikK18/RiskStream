import json
import math

import numpy as np
import polars as pl
import pytest

from riskstream.data.adapters.ieee_cis import SECONDS_PER_DAY
from riskstream.features.ieee_cis import IEEERegistry, run_build_features
from riskstream.features.ieee_online import IEEEOnlineFeatures
from tests.unit.test_ieee_cis import _tiny_splits


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    root = tmp_path_factory.mktemp("ieee_replay")
    canonical = _tiny_splits(root)
    directory = root / "features"
    run_build_features(splits_dir=root / "splits", out_dir=directory)
    registry = IEEERegistry.load(directory)
    encoders = json.loads((directory / "encoders.json").read_bytes())
    pipeline = IEEEOnlineFeatures(registry, encoders)
    inputs = canonical.select(pipeline.input_names)
    return pipeline, inputs, directory, encoders


def test_online_matches_saved_features(replay):
    pipeline, inputs, directory, _ = replay
    assert set(inputs["has_identity"]) == {0, 1}
    expected = pl.concat([pl.read_parquet(directory / f"{split}.parquet", columns=list(pipeline.names))
                          for split in ("train", "val", "test")])
    actual = []
    for event in inputs.iter_rows(named=True):
        features = pipeline.transform(json.loads(json.dumps(event, allow_nan=False)))
        assert tuple(features) == pipeline.names
        actual.append(list(features.values()))
    np.testing.assert_array_equal(actual, expected.to_numpy().astype(np.float32))


def test_replay_boundaries_and_unknown_values(replay):
    pipeline, inputs, _, encoders = replay
    event = inputs.row(0, named=True)
    event.update(amount=12.345, event_time_s=2 * SECONDS_PER_DAY - 1, ProductCD="unknown",
                 card1=999999, M1=None, M2="F", M3="T")
    first = pipeline.transform(event)
    assert event["amount"] == 12.345
    assert first["amount"] == float(np.float32(12.345))
    assert first["log_amount"] == float(np.float32(math.log1p(12.345)))
    assert first["amount_cents"] == round((12.345 % 1) * 100)
    assert first["ProductCD_code"] == len(encoders["categorical"]["ProductCD"]["vocabulary"])
    assert first["ProductCD_freq"] == first["card1_freq"] == 0
    assert math.isnan(first["M1"]) and first["M2"] == 0 and first["M3"] == 1
    assert (first["day_of_week"], first["hour_of_day"]) == (0, 23)
    second = pipeline.transform(event | {"event_time_s": 2 * SECONDS_PER_DAY})
    assert (second["day_of_week"], second["hour_of_day"]) == (1, 0)


@pytest.mark.parametrize("change", [
    {"is_fraud": 1}, {"isFraud": 0}, {"score": .5}, {"day": 42}, {"transaction_id": "x"},
    {"amount": 0}, {"amount": True}, {"amount": float("nan")}, {"C1": float("inf")},
    {"card1": 1.5}, {"M1": "X"}, {"ProductCD": 42}, {"event_time_s": 86399},
    {"has_identity": 2}, {"has_identity": 0, "DeviceType": "mobile"},
])
def test_invalid_event(replay, change):
    pipeline, inputs, _, _ = replay
    with pytest.raises(ValueError):
        pipeline.transform(inputs.row(0, named=True) | change)


def test_omitted_field_is_distinct_from_null(replay):
    pipeline, inputs, _, _ = replay
    event = inputs.row(0, named=True)
    del event["M1"]
    with pytest.raises(ValueError):
        pipeline.transform(event)
