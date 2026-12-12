"""AWS configuration API: IAM user keys, or only a bucket (the EC2 instance role)."""

import pytest

from tests.conftest_utils import client, get_auth_headers

pytestmark = pytest.mark.ci  # make tests-ci: representative fast sample

URL = "/v0/account/aws_config"
# Fake values in the right format, built at run time so secret scanners do not flag the source.
KEY_ID = "AKIA" + "TEST" * 4
SECRET = "Ab1+" * 10


@pytest.mark.asyncio
async def test_bucket_only_uses_instance_role(test_db, mock_auth):
    r = client.post(URL, json={"s3_bucket_name": "my-bucket"}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    cfg = client.get(URL, headers=get_auth_headers()).json()
    effective = cfg.pop("effective_regions")
    assert cfg.pop("setup_check") is None  # never run
    assert cfg == {
        "access_key_id": "",
        "secret_access_key": "",
        "s3_bucket_name": "my-bucket",
        "credentials": "instance_role",
        "region": "",
        "bedrock_region": "",
        "bedrock_scope": "",
    }
    assert effective["bedrock_scope"] == "global" and effective["ses"] == effective["region"]
    doc = await test_db.cloud_config.find_one({"type": "aws"})
    assert "access_key_id" not in doc and "secret_access_key" not in doc


@pytest.mark.asyncio
async def test_keys_then_instance_role(test_db, mock_auth):
    r = client.post(
        URL,
        json={"access_key_id": KEY_ID, "secret_access_key": SECRET, "s3_bucket_name": "b1"},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    cfg = client.get(URL, headers=get_auth_headers()).json()
    assert cfg["access_key_id"] == KEY_ID and cfg["credentials"] == "access_keys"
    assert cfg["secret_access_key"] == "•" * 40

    # Switching to the instance role removes the stored keys.
    r = client.post(URL, json={"access_key_id": "", "secret_access_key": "", "s3_bucket_name": "b2"},
                    headers=get_auth_headers())
    assert r.status_code == 200, r.text
    cfg = client.get(URL, headers=get_auth_headers()).json()
    assert cfg["credentials"] == "instance_role" and cfg["s3_bucket_name"] == "b2"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"access_key_id": KEY_ID, "s3_bucket_name": "b"},  # secret missing
        {"secret_access_key": SECRET, "s3_bucket_name": "b"},  # key ID missing
        {"access_key_id": "short", "secret_access_key": SECRET, "s3_bucket_name": "b"},
        {"s3_bucket_name": "  "},
    ],
)
async def test_invalid(test_db, mock_auth, body):
    r = client.post(URL, json=body, headers=get_auth_headers())
    assert r.status_code == 400, r.text
