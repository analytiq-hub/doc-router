"""Check AWS setup, classify_aws_error, S3 encryption headers (docs/aws_region_support_plan.md, 3 and 4)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError, NoCredentialsError

import analytiq_data as ad
from analytiq_data.aws import regions as regions_mod
from tests.conftest_utils import client, get_auth_headers

pytestmark = pytest.mark.ci


def client_error(code: str, message: str = "", operation: str = "PutObject") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": message}}, operation)


@pytest.mark.parametrize(
    "exc, kind",
    [
        (NoCredentialsError(), "no_credentials"),
        (Exception("AWS credentials not configured. No static access keys ..."), "no_credentials"),
        (client_error("InvalidClientTokenId", "The security token included in the request is invalid."), "bad_credentials"),
        (client_error("SignatureDoesNotMatch"), "bad_credentials"),
        (client_error("ExpiredToken"), "expired_credentials"),
        (client_error("NoSuchBucket", "The specified bucket does not exist"), "no_such_bucket"),
        (client_error("AccessDenied", "User: arn:aws:sts::1:assumed-role/r/i is not authorized to perform: "
                      "kms:GenerateDataKey on resource: arn:aws:kms:eu-west-1:1:key/abc"), "kms_denied"),
        (client_error("AccessDenied", "User ... is not authorized to perform: s3:PutObject on resource ... "
                      "with an explicit deny in a resource-based policy"), "bucket_policy_requires_encryption"),
        (client_error("AccessDenied", "Access Denied"), "missing_permission"),
        (client_error("AccessDeniedException", "User: x is not authorized to perform: textract:StartDocumentTextDetection",
                      "StartDocumentTextDetection"), "missing_permission"),
        (client_error("InvalidS3ObjectException", "Unable to get object metadata from S3."), "textract_cannot_read"),
        (EndpointConnectionError(endpoint_url="https://textract.eu-south-2.amazonaws.com/"), "service_not_in_region"),
        (client_error("ProvisionedThroughputExceededException"), "throttled"),
        (client_error("MessageRejected", "Email address is not verified. The following identities failed"),
         "ses_unverified"),
        (client_error("SubscriptionRequiredException"), "not_subscribed"),
    ],
)
def test_classify_aws_error(exc, kind):
    problem = ad.aws.classify_aws_error(exc)
    assert problem is not None and problem.kind == kind
    assert problem.problem and problem.fix


def test_classify_aws_error_unknown_and_action():
    assert ad.aws.classify_aws_error(ValueError("something else")) is None
    assert ad.aws.classify_aws_error(client_error("InternalError")) is None
    p = ad.aws.classify_aws_error(client_error("AccessDenied", "Access Denied", "DeleteObject"))
    assert "s3:DeleteObject" in p.problem
    p = ad.aws.classify_aws_error(
        client_error("AccessDeniedException", "User: x is not authorized to perform: textract:GetDocumentAnalysis")
    )
    assert "textract:GetDocumentAnalysis" in p.problem


def test_s3_encryption_kwargs(monkeypatch):
    monkeypatch.delenv("AWS_S3_SSE", raising=False)
    monkeypatch.delenv("AWS_S3_SSE_KMS_KEY_ID", raising=False)
    assert ad.aws.s3_encryption_kwargs() == {}
    monkeypatch.setenv("AWS_S3_SSE", "aws:kms")
    assert ad.aws.s3_encryption_kwargs() == {"ServerSideEncryption": "aws:kms"}
    monkeypatch.setenv("AWS_S3_SSE_KMS_KEY_ID", "arn:aws:kms:eu-west-1:1:key/abc")
    assert ad.aws.s3_encryption_kwargs() == {
        "ServerSideEncryption": "aws:kms",
        "SSEKMSKeyId": "arn:aws:kms:eu-west-1:1:key/abc",
    }
    monkeypatch.setenv("AWS_S3_SSE", "AES256")  # a key ID only goes with aws:kms
    assert ad.aws.s3_encryption_kwargs() == {"ServerSideEncryption": "AES256"}


class FakeService:
    """An AWS service client: each method returns its answer or raises it."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[tuple[str, dict]] = []

    def __getattr__(self, name):
        async def call(**kwargs):
            self.calls.append((name, kwargs))
            answer = self.answers.get(name, {})
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return call


class FakeAws:
    def __init__(self, services: dict, keys: bool = False):
        self.services = services
        self.aws_access_key_id = "AKIA" if keys else ""

    def client(self, name):
        service = self.services[name]

        class Ctx:
            async def __aenter__(self):
                return service

            async def __aexit__(self, *a):
                return False

        return Ctx()


def healthy_services(**overrides) -> dict:
    services = {
        "sts": FakeService({"get_caller_identity": {"Arn": "arn:aws:sts::123:assumed-role/docrouter/i-1"}}),
        "s3": FakeService({
            "head_bucket": {"BucketRegion": "eu-west-2"},
            "get_bucket_encryption": {"ServerSideEncryptionConfiguration": {"Rules": [
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "key-1"},
                 "BucketKeyEnabled": True}]}},
        }),
        "textract": FakeService({"get_document_text_detection": client_error("InvalidJobIdException", "", "GetDocumentTextDetection")}),
        "ses": FakeService({"get_identity_verification_attributes": {"VerificationAttributes": {
            "example.com": {"VerificationStatus": "Success"}}}}),
    }
    services.update(overrides)
    return services


@pytest.fixture
def aws_setup(test_db, monkeypatch):
    monkeypatch.setattr(regions_mod, "_bucket_regions", {})
    monkeypatch.setattr(regions_mod, "_bucket_region_failed_at", {})

    async def install(services, keys=False):
        await test_db.cloud_config.insert_one({"type": "aws", "s3_bucket_name": "docs-bucket", "region": "eu-west-1"})
        regions_called: list[str] = []

        async def get_client(analytiq_client, region_name="us-east-1"):
            regions_called.append(region_name)
            return FakeAws(services, keys)

        monkeypatch.setattr(ad.aws, "get_aws_client_async", get_client)
        return regions_called

    return install


def by_name(result):
    return {c["name"]: c for c in result["checks"]}


@pytest.mark.asyncio
async def test_setup_check_all_ok(aws_setup, test_db):
    services = healthy_services()
    regions_called = await aws_setup(services)
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client(), ses_sender="noreply@example.com")
    checks = by_name(result)
    assert result["ok"], result
    assert [c["status"] for c in result["checks"]] == ["ok"] * len(result["checks"])
    assert {c["name"]: c["service"] for c in result["checks"]} == {
        "Credentials": "credentials", "Bucket location": "s3", "Bucket access": "s3", "Bucket encryption": "s3",
        "Bucket upload": "s3", "Bucket blob store": "s3", "Textract": "textract", "Amazon SES": "ses",
    }
    assert "eu-west-2" in checks["Bucket location"]["detail"]
    assert "Bucket Keys" not in checks["Bucket encryption"]["detail"] and "key-1" in checks["Bucket encryption"]["detail"]
    assert checks["Textract"]["detail"] == "Textract answers in eu-west-2"  # the bucket's region
    assert "example.com is verified in eu-west-1" in checks["Amazon SES"]["detail"]
    assert "eu-west-2" in regions_called and "eu-west-1" in regions_called
    # The test file went under textract/tmp/ and was deleted.
    put = [kw for name, kw in services["s3"].calls if name == "put_object"][0]
    assert put["Key"].startswith("textract/tmp/docrouter-setup-check-")
    assert any(name == "delete_object" and kw["Key"] == put["Key"] for name, kw in services["s3"].calls)
    # The result is stored, and the bucket's region is now known.
    doc = await test_db.cloud_config.find_one({"type": "aws"})
    assert doc["setup_check"]["ok"] is True
    assert result["regions"]["bucket_region"] == "eu-west-2"
    assert not any(k.startswith("_") for c in result["checks"] for k in c)


@pytest.mark.asyncio
async def test_setup_check_kms_denied_upload(aws_setup, monkeypatch):
    monkeypatch.setenv("AWS_S3_SSE", "aws:kms")
    monkeypatch.setenv("AWS_S3_SSE_KMS_KEY_ID", "key-2")
    s3 = healthy_services()["s3"]
    s3.answers["put_object"] = client_error(
        "AccessDenied", "User x is not authorized to perform: kms:GenerateDataKey on resource: key-2"
    )
    services = healthy_services(s3=s3)
    await aws_setup(services)
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    upload = by_name(result)["Bucket upload"]
    assert not result["ok"] and upload["status"] == "failed"
    assert "KMS key" in upload["detail"] and "kms:GenerateDataKey" in upload["fix"]
    put = [kw for name, kw in s3.calls if name == "put_object"][0]
    assert put["ServerSideEncryption"] == "aws:kms" and put["SSEKMSKeyId"] == "key-2"
    assert "Amazon SES" not in by_name(result)  # email not sent with SES


@pytest.mark.asyncio
async def test_setup_check_no_credentials_skips_the_rest(aws_setup, monkeypatch):
    await aws_setup(healthy_services())
    monkeypatch.setattr(ad.aws, "get_aws_client_async", AsyncMock(side_effect=Exception(
        "AWS credentials not configured. No static access keys found")))
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client(), ses_sender="a@example.com")
    checks = by_name(result)
    assert checks["Credentials"]["status"] == "failed" and "IAM role" in checks["Credentials"]["fix"]
    assert {checks["Bucket"]["status"], checks["Textract"]["status"], checks["Amazon SES"]["status"]} == {"skipped"}


@pytest.mark.asyncio
async def test_setup_check_textract_not_in_region_and_ses_unverified(aws_setup):
    services = healthy_services(
        textract=FakeService({"get_document_text_detection": EndpointConnectionError(
            endpoint_url="https://textract.eu-west-2.amazonaws.com/")}),
        ses=FakeService({"get_identity_verification_attributes": {"VerificationAttributes": {}}}),
    )
    await aws_setup(services)
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client(), ses_sender="noreply@example.com")
    checks = by_name(result)
    assert checks["Textract"]["status"] == "failed" and "eu-west-2" in checks["Textract"]["detail"]
    assert checks["Amazon SES"]["status"] == "failed" and "not verified" in checks["Amazon SES"]["detail"]


@pytest.mark.asyncio
async def test_setup_check_head_bucket_refused_still_gives_the_region(aws_setup):
    s3 = healthy_services()["s3"]
    s3.answers["head_bucket"] = ClientError(
        {"Error": {"Code": "403", "Message": "Forbidden"},
         "ResponseMetadata": {"HTTPStatusCode": 403, "HTTPHeaders": {"x-amz-bucket-region": "eu-central-1"}}},
        "HeadBucket",
    )
    await aws_setup(healthy_services(s3=s3))
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    checks = by_name(result)
    assert "eu-central-1" in checks["Bucket location"]["detail"]
    assert checks["Bucket access"]["status"] == "failed" and "s3:ListBucket" in checks["Bucket access"]["detail"]
    assert checks["Textract"]["detail"] == "Textract answers in eu-central-1"
    assert checks["Bucket upload"]["status"] == "ok"  # PutObject is a separate permission


@pytest.mark.asyncio
async def test_setup_check_no_such_bucket(aws_setup):
    s3 = healthy_services()["s3"]
    s3.answers["head_bucket"] = ClientError(
        {"Error": {"Code": "NoSuchBucket", "Message": "The specified bucket does not exist"},
         "ResponseMetadata": {"HTTPStatusCode": 404, "HTTPHeaders": {}}},
        "HeadBucket",
    )
    await aws_setup(healthy_services(s3=s3))
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    bucket = by_name(result)["Bucket"]
    assert bucket["status"] == "failed" and "does not exist" in bucket["detail"]


@pytest.mark.asyncio
async def test_setup_check_encryption_not_readable_is_a_note(aws_setup):
    s3 = healthy_services()["s3"]
    s3.answers["get_bucket_encryption"] = client_error("AccessDenied", "Access Denied", "GetBucketEncryption")
    await aws_setup(healthy_services(s3=s3))
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    assert by_name(result)["Bucket encryption"]["status"] == "warning"
    assert result["ok"]


@pytest.mark.asyncio
async def test_setup_check_api(aws_setup, mock_auth, monkeypatch):
    monkeypatch.setenv("EMAIL_TRANSPORT", "none")  # independent of SES_FROM_EMAIL in a local .env
    await aws_setup(healthy_services())
    r = client.post("/v0/account/aws_config/check", headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    cfg = client.get("/v0/account/aws_config", headers=get_auth_headers()).json()
    assert cfg["setup_check"]["ok"] is True
    assert {c["name"] for c in cfg["setup_check"]["checks"]} >= {"Credentials", "Bucket upload", "Textract"}


@pytest.mark.asyncio
async def test_page_uses_the_bucket_region_of_the_last_check(test_db, mock_auth, monkeypatch):
    """After a restart (empty in-memory cache), the settings show the region the last check found."""
    monkeypatch.setattr(regions_mod, "_bucket_regions", {})
    monkeypatch.setattr(regions_mod, "_bucket_region_failed_at", {})
    last = {"checked_at": "2026-12-12T00:00:00", "bucket": "docs-bucket", "ok": True,
            "regions": {"bucket_region": "eu-west-2"}, "checks": []}
    monkeypatch.setenv("AWS_S3_BUCKET_NAME", "docs-bucket")
    await test_db.cloud_config.insert_one({"type": "aws", "setup_check": last})
    eff = client.get("/v0/account/aws_config", headers=get_auth_headers()).json()["effective_regions"]
    assert (eff["bucket_region"], eff["s3"], eff["textract"]) == ("eu-west-2", "eu-west-2", "eu-west-2")

    # A check for another bucket is not used.
    monkeypatch.setattr(regions_mod, "_bucket_regions", {})
    monkeypatch.setenv("AWS_S3_BUCKET_NAME", "other-bucket")
    eff = client.get("/v0/account/aws_config", headers=get_auth_headers()).json()["effective_regions"]
    assert eff["bucket_region"] is None


@pytest.mark.asyncio
async def test_setup_check_role_not_assumed(aws_setup):
    """The keys work but DocRouter runs as the user: a problem on Credentials; the other checks still run."""
    services = healthy_services(sts=FakeService({"get_caller_identity": {
        "Arn": "arn:aws:iam::123456789012:user/docrouter-app-user", "Account": "123456789012"}}))
    await aws_setup(services, keys=True)
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    creds = by_name(result)["Credentials"]
    assert creds["status"] == "failed"
    assert "could not assume arn:aws:iam::123456789012:role/docrouter-app-role" in creds["detail"]
    assert by_name(result)["Textract"]["status"] == "ok"  # not skipped


@pytest.mark.asyncio
async def test_setup_check_environment_provides_a_user(aws_setup):
    services = healthy_services(sts=FakeService({"get_caller_identity": {
        "Arn": "arn:aws:iam::123456789012:user/dev", "Account": "123456789012"}}))
    await aws_setup(services, keys=False)
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    assert by_name(result)["Credentials"]["status"] == "warning"
