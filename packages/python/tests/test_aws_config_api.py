"""AWS configuration API: IAM user keys, or the EC2 instance role. The bucket is AWS_S3_BUCKET_NAME,
shown and never stored."""

import pytest

import analytiq_data as ad

from tests.conftest_utils import client, get_auth_headers

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

URL = "/v0/account/aws_config"
# Fake values in the right format, built at run time so secret scanners do not flag the source.
KEY_ID = "AKIA" + "TEST" * 4
SECRET = "Ab1+" * 10


@pytest.mark.asyncio
async def test_bucket_only_uses_instance_role(test_db, mock_auth, default_blob_bucket):
    """A bucket sent by an older client is ignored: the bucket is AWS_S3_BUCKET_NAME."""
    r = client.post(URL, json={"s3_bucket_name": "my-bucket"}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    cfg = client.get(URL, headers=get_auth_headers()).json()
    effective = cfg.pop("effective_regions")
    assert cfg.pop("setup_check") is None  # never run
    assert cfg == {
        "access_key_id": "",
        "secret_access_key": "",
        "s3_bucket_name": default_blob_bucket,
        "credentials": "instance_role",
        "region": "",
        "bedrock_region": "",
        "bedrock_scope": "",
    }
    assert effective["bedrock_scope"] == "global" and effective["ses"] == effective["region"]
    doc = await test_db.cloud_config.find_one({"type": "aws"})
    assert "access_key_id" not in doc and "secret_access_key" not in doc
    assert "s3_bucket_name" not in doc


@pytest.mark.asyncio
async def test_keys_then_instance_role(test_db, mock_auth, default_blob_bucket):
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
    assert cfg["credentials"] == "instance_role" and cfg["s3_bucket_name"] == default_blob_bucket


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"access_key_id": KEY_ID, "s3_bucket_name": "b"},  # secret missing
        {"secret_access_key": SECRET, "s3_bucket_name": "b"},  # key ID missing
        {"access_key_id": "short", "secret_access_key": SECRET, "s3_bucket_name": "b"},
    ],
)
async def test_invalid(test_db, mock_auth, body):
    r = client.post(URL, json=body, headers=get_auth_headers())
    assert r.status_code == 400, r.text


@pytest.mark.asyncio
async def test_edit_settings_keeps_the_stored_secret(test_db, mock_auth):
    """Editing the bucket or regions with the Access Key ID shown and the secret left empty keeps the keys."""
    r = client.post(
        URL,
        json={"credentials": "access_keys", "access_key_id": KEY_ID, "secret_access_key": SECRET, "s3_bucket_name": "b1"},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    before = await test_db.cloud_config.find_one({"type": "aws"})

    r = client.post(
        URL,
        json={"credentials": "access_keys", "access_key_id": KEY_ID, "secret_access_key": "",
              "s3_bucket_name": "b2", "region": "eu-west-1"},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    after = await test_db.cloud_config.find_one({"type": "aws"})
    assert after["secret_access_key"] == before["secret_access_key"]
    keys = await ad.cloud.get_aws_config_dict(ad.common.get_analytiq_client())
    assert (keys["aws_access_key_id"], keys["aws_secret_access_key"]) == (KEY_ID, SECRET)
    assert after["region"] == "eu-west-1"
    assert "s3_bucket_name" not in after  # "b2" is ignored: the bucket is not editable


@pytest.mark.asyncio
async def test_new_key_id_needs_its_secret(test_db, mock_auth):
    client.post(URL, json={"access_key_id": KEY_ID, "secret_access_key": SECRET, "s3_bucket_name": "b"},
                headers=get_auth_headers())
    other_key = "AKIA" + "OTHR" * 4
    r = client.post(
        URL, json={"credentials": "access_keys", "access_key_id": other_key, "s3_bucket_name": "b"},
        headers=get_auth_headers(),
    )
    assert r.status_code == 400 and "Secret Access Key" in r.text
    keys = await ad.cloud.get_aws_config_dict(ad.common.get_analytiq_client())
    assert keys["aws_access_key_id"] == KEY_ID  # unchanged


@pytest.mark.asyncio
async def test_access_keys_without_a_stored_secret(test_db, mock_auth):
    # Instance role first: there is no stored secret to keep.
    client.post(URL, json={"s3_bucket_name": "b"}, headers=get_auth_headers())
    r = client.post(URL, json={"credentials": "access_keys", "access_key_id": KEY_ID, "s3_bucket_name": "b"},
                    headers=get_auth_headers())
    assert r.status_code == 400 and "Secret Access Key" in r.text


@pytest.mark.asyncio
async def test_explicit_instance_role_removes_the_keys(test_db, mock_auth):
    client.post(URL, json={"access_key_id": KEY_ID, "secret_access_key": SECRET, "s3_bucket_name": "b"},
                headers=get_auth_headers())
    # Key fields sent along (e.g. still in the form) are ignored with instance_role.
    r = client.post(URL, json={"credentials": "instance_role", "access_key_id": KEY_ID, "s3_bucket_name": "b"},
                    headers=get_auth_headers())
    assert r.status_code == 200, r.text
    doc = await test_db.cloud_config.find_one({"type": "aws"})
    assert "access_key_id" not in doc and "secret_access_key" not in doc
