"""AWS regions per service (docs/aws_region_support_plan.md, section 1)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from botocore.exceptions import ClientError

import pytest

import analytiq_data as ad
from analytiq_data.aws import regions as regions_mod
from tests.conftest_utils import client, get_auth_headers

pytestmark = pytest.mark.ci

URL = "/v0/account/aws_config"


@pytest.mark.parametrize(
    "config, bucket_region, defaults, expected",
    [
        # Nothing set: the default everywhere; scope global.
        ({}, None, {"region": "us-east-1"},
         {"region": "us-east-1", "s3": "us-east-1", "textract": "us-east-1", "ses": "us-east-1",
          "bedrock": "us-east-1", "bedrock_scope": "global"}),
        # The AMI's region (AWS_REGION) as default; the bucket elsewhere: S3 and Textract follow the bucket.
        ({}, "eu-central-1", {"region": "eu-west-1"},
         {"region": "eu-west-1", "s3": "eu-central-1", "textract": "eu-central-1", "ses": "eu-west-1",
          "bedrock": "eu-west-1", "bedrock_scope": "global"}),
        # region set; Bedrock follows it.
        ({"region": "ap-southeast-2"}, None, {"region": "us-east-1"},
         {"region": "ap-southeast-2", "s3": "ap-southeast-2", "textract": "ap-southeast-2",
          "ses": "ap-southeast-2", "bedrock": "ap-southeast-2", "bedrock_scope": "global"}),
        # bedrock_region and scope set.
        ({"region": "eu-west-1", "bedrock_region": "eu-central-1", "bedrock_scope": "geo"}, "eu-west-2",
         {"region": "us-east-1"},
         {"region": "eu-west-1", "s3": "eu-west-2", "textract": "eu-west-2", "ses": "eu-west-1",
          "bedrock": "eu-central-1", "bedrock_scope": "geo"}),
        # Unknown scope: global.
        ({"bedrock_scope": "planet"}, None, {"region": "us-east-1"},
         {"region": "us-east-1", "s3": "us-east-1", "textract": "us-east-1", "ses": "us-east-1",
          "bedrock": "us-east-1", "bedrock_scope": "global"}),
        # Deployment defaults for Bedrock (AWS_BEDROCK_REGION / AWS_BEDROCK_SCOPE).
        ({}, None, {"region": "eu-west-1", "bedrock_region": "eu-central-1", "bedrock_scope": "geo"},
         {"region": "eu-west-1", "s3": "eu-west-1", "textract": "eu-west-1", "ses": "eu-west-1",
          "bedrock": "eu-central-1", "bedrock_scope": "geo"}),
        # Saved settings take precedence over the deployment defaults.
        ({"region": "us-west-2", "bedrock_region": "us-east-1", "bedrock_scope": "global"}, None,
         {"region": "eu-west-1", "bedrock_region": "eu-central-1", "bedrock_scope": "geo"},
         {"region": "us-west-2", "s3": "us-west-2", "textract": "us-west-2", "ses": "us-west-2",
          "bedrock": "us-east-1", "bedrock_scope": "global"}),
        # No defaults at all.
        ({}, None, None,
         {"region": "us-east-1", "s3": "us-east-1", "textract": "us-east-1", "ses": "us-east-1",
          "bedrock": "us-east-1", "bedrock_scope": "global"}),
    ],
)
def test_resolve_regions(config, bucket_region, defaults, expected):
    assert ad.aws.resolve_regions(config, bucket_region, defaults) == expected


def test_env_defaults(monkeypatch):
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_BEDROCK_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_BEDROCK_SCOPE", "GEO")
    assert ad.aws.env_defaults() == {"region": "eu-west-1", "bedrock_region": "eu-central-1", "bedrock_scope": "geo"}
    monkeypatch.setenv("AWS_BEDROCK_REGION", "europe")
    monkeypatch.setenv("AWS_BEDROCK_SCOPE", "planet")
    monkeypatch.delenv("AWS_REGION")
    assert ad.aws.env_defaults() == {"region": "us-east-1", "bedrock_region": "", "bedrock_scope": ""}


def _head_error(code: str, status: int, region: str | None) -> ClientError:
    headers = {"x-amz-bucket-region": region} if region else {}
    return ClientError(
        {"Error": {"Code": code, "Message": ""}, "ResponseMetadata": {"HTTPStatusCode": status, "HTTPHeaders": headers}},
        "HeadBucket",
    )


class _HeadS3:
    def __init__(self, answer):
        self.answer = answer

    async def head_bucket(self, Bucket):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer, region, failed",
    [
        ({"BucketRegion": "eu-west-2"}, "eu-west-2", False),
        ({"ResponseMetadata": {"HTTPHeaders": {"x-amz-bucket-region": "us-east-1"}}}, "us-east-1", False),
        # Refused (no s3:ListBucket) or redirected: S3 still says the region.
        (_head_error("403", 403, "eu-central-1"), "eu-central-1", True),
        (_head_error("301", 301, "ap-south-1"), "ap-south-1", True),
        # No such bucket: no region.
        (_head_error("404", 404, None), None, True),
    ],
)
async def test_head_bucket_region(answer, region, failed):
    found, error = await ad.aws.head_bucket_region(_HeadS3(answer), "b")
    assert found == region
    assert (error is not None) == failed


def test_valid_region_and_default(monkeypatch):
    for good in ("us-east-1", "eu-central-2", "us-gov-west-1", "ap-southeast-4"):
        assert ad.aws.is_valid_region(good)
    for bad in ("", "us-east", "US-EAST-1", "eu_west_1", "us-east-1; rm"):
        assert not ad.aws.is_valid_region(bad)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    assert ad.aws.default_region() == "eu-west-3"
    monkeypatch.setenv("AWS_REGION", "garbage")
    assert ad.aws.default_region() == "us-east-1"


class _S3:
    def __init__(self, answer):
        self.calls = 0
        self.answer = answer

    async def head_bucket(self, Bucket):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"BucketRegion": self.answer}


def _fake_aws_client(s3):
    class Ctx:
        async def __aenter__(self):
            return s3

        async def __aexit__(self, *a):
            return False

    return SimpleNamespace(client=lambda name: Ctx())


@pytest.mark.asyncio
async def test_bucket_region_lookup_is_cached_and_failures_retried(monkeypatch):
    monkeypatch.setattr(regions_mod, "_bucket_regions", {})
    monkeypatch.setattr(regions_mod, "_bucket_region_failed_at", {})
    analytiq_client = SimpleNamespace(env="test")

    s3 = _S3("eu-west-2")
    monkeypatch.setattr(ad.aws, "get_aws_client_async", AsyncMock(return_value=_fake_aws_client(s3)))
    assert await ad.aws.get_bucket_region(analytiq_client, "b1", "us-east-1", lookup=False) is None
    assert await ad.aws.get_bucket_region(analytiq_client, "b1", "us-east-1") == "eu-west-2"
    assert await ad.aws.get_bucket_region(analytiq_client, "b1", "us-east-1") == "eu-west-2"
    assert await ad.aws.get_bucket_region(analytiq_client, "b1", "us-east-1", lookup=False) == "eu-west-2"
    assert s3.calls == 1

    # A failed lookup: None (callers fall back to region), not retried within the retry delay.
    s3 = _S3(Exception("AccessDenied"))
    monkeypatch.setattr(ad.aws, "get_aws_client_async", AsyncMock(return_value=_fake_aws_client(s3)))
    assert await ad.aws.get_bucket_region(analytiq_client, "b2", "us-east-1") is None
    assert await ad.aws.get_bucket_region(analytiq_client, "b2", "us-east-1") is None
    assert s3.calls == 1
    monkeypatch.setattr(regions_mod, "_BUCKET_RETRY_SECS", 0.0)
    assert await ad.aws.get_bucket_region(analytiq_client, "b2", "us-east-1") is None
    assert s3.calls == 2


@pytest.mark.asyncio
async def test_get_aws_client_for_uses_the_service_region(test_db, monkeypatch):
    analytiq_client = ad.common.get_analytiq_client()
    await test_db.cloud_config.insert_one(
        {"type": "aws", "s3_bucket_name": "b", "region": "eu-west-1", "bedrock_region": "eu-central-1"}
    )
    monkeypatch.setattr(regions_mod, "get_bucket_region", AsyncMock(return_value="eu-west-2"))
    get_client = AsyncMock(side_effect=lambda c, region_name: f"client:{region_name}")
    monkeypatch.setattr(ad.aws, "get_aws_client_async", get_client)

    assert await ad.aws.get_aws_client_for(analytiq_client, "textract") == "client:eu-west-2"
    assert await ad.aws.get_aws_client_for(analytiq_client, "s3") == "client:eu-west-2"
    assert await ad.aws.get_aws_client_for(analytiq_client, "ses") == "client:eu-west-1"
    assert await ad.aws.get_aws_client_for(analytiq_client, "bedrock") == "client:eu-central-1"


@pytest.mark.asyncio
async def test_bedrock_params_use_bedrock_region(test_db, monkeypatch):
    await test_db.cloud_config.insert_one({"type": "aws", "s3_bucket_name": "b", "bedrock_region": "eu-central-1"})
    monkeypatch.setattr(regions_mod, "get_bucket_region", AsyncMock(return_value=None))
    fake = MagicMock(region_name="eu-central-1", litellm_credentials=AsyncMock(return_value={}))
    get_client = AsyncMock(return_value=fake)
    monkeypatch.setattr(ad.aws, "get_aws_client_async", get_client)
    params: dict = {}
    from analytiq_data.llm.llm_aws import add_aws_params

    await add_aws_params(ad.common.get_analytiq_client(), params)
    assert get_client.await_args.kwargs["region_name"] == "eu-central-1"
    assert params["aws_region_name"] == "eu-central-1"


@pytest.mark.asyncio
async def test_aws_config_api_regions(test_db, mock_auth):
    body = {"s3_bucket_name": "b", "region": "eu-west-1", "bedrock_region": "eu-central-1", "bedrock_scope": "geo"}
    r = client.post(URL, json=body, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    cfg = client.get(URL, headers=get_auth_headers()).json()
    assert (cfg["region"], cfg["bedrock_region"], cfg["bedrock_scope"]) == ("eu-west-1", "eu-central-1", "geo")
    eff = cfg["effective_regions"]
    assert (eff["ses"], eff["bedrock"], eff["bedrock_scope"]) == ("eu-west-1", "eu-central-1", "geo")
    # The bucket's region is not looked up when reading the settings: S3/Textract show region until known.
    assert eff["bucket_region"] is None and eff["textract"] == "eu-west-1"

    # Saving without the region fields clears them (defaults again).
    r = client.post(URL, json={"s3_bucket_name": "b"}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    doc = await test_db.cloud_config.find_one({"type": "aws"})
    assert not {"region", "bedrock_region", "bedrock_scope"} & set(doc)

    for bad in ({"region": "Europe"}, {"bedrock_region": "eu-west"}, {"bedrock_scope": "planet"}):
        r = client.post(URL, json={"s3_bucket_name": "b", **bad}, headers=get_auth_headers())
        assert r.status_code == 400, (bad, r.text)
