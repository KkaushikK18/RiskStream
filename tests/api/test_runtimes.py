import json
import shutil

from tests.api.conftest import auth, txn


def test_model_selector_defaults_to_paysim(make_client):
    client = make_client(ieee_model_bundle_path=None, ieee_policy_path=None, ieee_features_path=None)
    assert client.get("/health/models/ieee_cis").json()["status"] == "disabled"
    assert client.get("/health/models/paysim").status_code == 200
    original = client.get("/v1/model", headers=auth("reader"))
    explicit = client.get("/v1/model?dataset=paysim", headers=auth("reader"))
    assert original.json() == explicit.json()
    assert client.get("/v1/model?dataset=unknown", headers=auth("reader")).status_code == 422
    assert client.get("/v1/model?dataset=ieee_cis", headers=auth("scorer")).status_code == 403


def test_broken_ieee_configuration_is_isolated(make_client):
    client = make_client(ieee_features_path="missing", ieee_model_bundle_path="missing",
                         ieee_policy_path="missing")
    health = client.get("/health/models/ieee_cis")
    assert health.status_code == 503
    assert health.json()["status"] == "unavailable"
    assert client.get("/v1/model?dataset=ieee_cis", headers=auth("reader")).status_code == 503
    assert client.get("/health/ready").status_code == 200
    assert client.post("/v1/score", json=txn(), headers=auth()).status_code == 201


def test_feature_order_must_match_even_with_valid_schema_hash(make_client, artifacts, tmp_path):
    directory = tmp_path / "reordered"
    shutil.copytree(artifacts["bundle"], directory)
    path = directory / "metadata.json"
    metadata = json.loads(path.read_text())
    metadata["features"].reverse()
    path.write_text(json.dumps(metadata))
    client = make_client(model_bundle_path=directory)
    assert client.get("/health/models/paysim").status_code == 503
    assert client.get("/health/ready").status_code == 503
