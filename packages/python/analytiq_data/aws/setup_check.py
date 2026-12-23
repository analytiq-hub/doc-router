"""Check AWS setup (docs/aws_region_support_plan.md, section 3).

Run by the "Check AWS setup" button in System > AWS, after the AWS configuration is saved, and at startup
when AWS is configured (logged). Each check gives one line: OK, or the problem and the fix
(``classify_aws_error``). The last result is stored with the AWS configuration.

| Check       | Calls                                                                                |
|-------------|--------------------------------------------------------------------------------------|
| Credentials | sts:GetCallerIdentity                                                                |
| Bucket      | HeadBucket (region and access), GetBucketEncryption, put + delete under textract/tmp/  |
| Textract    | GetDocumentTextDetection with a made-up job ID, in the bucket's region               |
| SES         | GetIdentityVerificationAttributes for the sender (only when email is sent with SES)  |
| Bedrock     | per enabled Bedrock model, in the Bedrock region: GetFoundationModelAvailability; for     |
|             | profile models, the computed profile ID in ListInferenceProfiles (only if Bedrock is on) |
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

from botocore.exceptions import ClientError

import analytiq_data as ad

logger = logging.getLogger(__name__)

__all__ = ["get_last_setup_check", "log_setup_check", "run_setup_check"]

CHECK_TIMEOUT_SECS = 30.0
# Textract answers InvalidJobIdException for a well-formed ID that does not exist: the call reached
# Textract in that region and was allowed.
_FAKE_JOB_ID = "0" * 64


def _service(name: str) -> str:
    """The service a check belongs to (one row per service in System > AWS)."""
    if name == "Credentials":
        return "credentials"
    if name.startswith("Bucket"):
        return "s3"
    if name.startswith("Bedrock"):
        return "bedrock"
    if name == "Amazon SES":
        return "ses"
    return name.lower()


def _result(name: str, ok: bool, detail: str = "", fix: str = "", status: str | None = None) -> dict:
    return {
        "name": name,
        "service": _service(name),
        "status": status or ("ok" if ok else "failed"),
        "detail": detail,
        "fix": fix,
    }


def _failure(name: str, exc: BaseException, context: str = "") -> dict:
    problem = ad.aws.classify_aws_error(exc)
    if problem:
        return _result(name, False, f"{context}{problem.problem}", problem.fix)
    return _result(name, False, f"{context}{type(exc).__name__}: {exc}")


async def _timed(coro: Awaitable[Any]) -> Any:
    return await asyncio.wait_for(coro, timeout=CHECK_TIMEOUT_SECS)


async def _check_credentials(aws_client) -> dict:
    async with aws_client.client("sts") as sts:
        identity = await sts.get_caller_identity()
    arn = identity.get("Arn", "")
    uses_keys = bool(aws_client.aws_access_key_id)
    how = "access keys" if uses_keys else "IAM role from the environment"
    is_user = ":user/" in arn
    if uses_keys and is_user:
        # The keys work, but DocRouter could not assume the role: it runs with the user's own permissions.
        role = ad.aws.expected_role_arn(arn)
        if role:
            result = _result(
                "Credentials", False, f"DocRouter could not assume {role}; it runs as {arn} with the user's own permissions",
                f"Create the role {role}, or let it trust {arn} (see How to give DocRouter AWS permissions).",
            )
        else:
            result = _result(
                "Credentials", False, f"{arn} does not follow the naming rule (<name>-user assumes <name>-role); "
                "DocRouter runs with the user's own permissions",
                "Use an IAM user named <name>-user with a role <name>-role (see How to give DocRouter AWS permissions).",
            )
    elif not uses_keys and is_user:
        result = _result(
            "Credentials", True, f"{arn}: the environment provides an IAM user, not a role (e.g. an AWS profile "
            "with access keys)", status="warning",
        )
    else:
        result = _result("Credentials", True, f"{arn} ({how})")
    result["_signed_in"] = True  # an identity was found, even if not the intended one
    return result


async def _check_bucket(analytiq_client, aws_client, bucket: str, region: str) -> tuple[list[dict], str | None]:
    """Bucket checks; returns the results and the bucket's region (None if not found)."""
    results: list[dict] = []
    async with aws_client.client("s3") as s3:
        bucket_region, error = await ad.aws.head_bucket_region(s3, bucket)
    if not bucket_region:
        results.append(_failure("Bucket", error or RuntimeError("S3 did not say the bucket's region"), f"{bucket}: "))
        return results, None
    ad.aws.remember_bucket_region(analytiq_client, bucket, bucket_region)
    results.append(_result("Bucket location", True, f"{bucket} is in {bucket_region}; S3 and Textract run there"))

    regional = await ad.aws.get_aws_client_async(analytiq_client, region_name=bucket_region)
    async with regional.client("s3") as s3:
        if error is None:
            results.append(_result("Bucket access", True, f"DocRouter can open {bucket}"))
        else:
            # HeadBucket from another region's endpoint can be redirected (301): ask in the bucket's region.
            _, error = await ad.aws.head_bucket_region(s3, bucket)
            if error is None:
                results.append(_result("Bucket access", True, f"DocRouter can open {bucket}"))
            else:
                results.append(_failure("Bucket access", error))

        try:
            enc = await s3.get_bucket_encryption(Bucket=bucket)
            rules = enc.get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
            default = (rules[0].get("ApplyServerSideEncryptionByDefault", {}) if rules else {})
            algorithm = default.get("SSEAlgorithm", "none")
            key = default.get("KMSMasterKeyID")
            bucket_key = rules[0].get("BucketKeyEnabled") if rules else None
            detail = f"default encryption {algorithm}" + (f" with key {key}" if key else "")
            if algorithm.startswith("aws:kms") and not bucket_key:
                detail += "; enabling S3 Bucket Keys lowers KMS requests and cost"
            results.append(_result("Bucket encryption", True, detail))
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code == "ServerSideEncryptionConfigurationNotFoundError":
                results.append(_result("Bucket encryption", True, "no default encryption configured"))
            elif ad.aws.classify_aws_error(e) and ad.aws.classify_aws_error(e).kind == "missing_permission":
                # Informational only: DocRouter does not need to read the encryption settings to work.
                results.append(_result(
                    "Bucket encryption", True,
                    "encryption settings not readable (s3:GetEncryptionConfiguration not allowed); the upload "
                    "check still covers encrypted uploads", status="warning",
                ))
            else:
                results.append(_failure("Bucket encryption", e))

        key = f"textract/tmp/docrouter-setup-check-{uuid.uuid4().hex}"
        encryption = ad.aws.s3_encryption_kwargs()
        try:
            await s3.put_object(Bucket=bucket, Key=key, Body=b"DocRouter setup check", **encryption)
        except Exception as e:
            results.append(_failure("Bucket upload", e, f"upload to s3://{bucket}/textract/tmp/: "))
            return results, bucket_region
        try:
            await s3.delete_object(Bucket=bucket, Key=key)
            headers = f" with {', '.join(f'{k}={v}' for k, v in encryption.items())}" if encryption else ""
            results.append(_result("Bucket upload", True, f"uploaded and deleted a test file under textract/tmp/{headers}"))
        except Exception as e:
            results.append(_failure("Bucket upload", e, f"uploaded s3://{bucket}/{key} but could not delete it: "))
    return results, bucket_region


async def _check_blob_store(analytiq_client) -> dict:
    ok, detail = await ad.blobstore.check_store(ad.blobstore.make_s3_store(analytiq_client))
    fix = "" if ok else "Allow s3:PutObject, GetObject, DeleteObject and ListBucket on <env>/* in the bucket."
    return _result("Bucket blob store", ok, detail, fix)


async def _check_textract(analytiq_client, region: str) -> dict:
    aws_client = await ad.aws.get_aws_client_async(analytiq_client, region_name=region)
    try:
        async with aws_client.client("textract") as textract:
            await textract.get_document_text_detection(JobId=_FAKE_JOB_ID)
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") == "InvalidJobIdException":
            return _result("Textract", True, f"Textract answers in {region}")
        raise
    return _result("Textract", True, f"Textract answers in {region}")


async def _check_ses(analytiq_client, region: str, sender: str) -> dict:
    aws_client = await ad.aws.get_aws_client_async(analytiq_client, region_name=region)
    identities = [sender]
    domain = sender.rsplit("@", 1)[-1] if "@" in sender else ""
    if domain:
        identities.append(domain)
    async with aws_client.client("ses") as ses:
        response = await ses.get_identity_verification_attributes(Identities=identities)
    attrs = response.get("VerificationAttributes", {})
    verified = [i for i in identities if attrs.get(i, {}).get("VerificationStatus") == "Success"]
    if verified:
        return _result("Amazon SES", True, f"{verified[0]} is verified in {region}")
    return _result(
        "Amazon SES", False, f"{sender} is not verified in Amazon SES in {region}",
        f"Verify {sender} or {domain or 'its domain'} in Amazon SES in {region}.",
    )


def _availability_problem(availability: dict, *, need_region: bool) -> str:
    """What GetFoundationModelAvailability says is missing (empty when the model can be called)."""
    problems = []
    if need_region and availability.get("regionAvailability") not in (None, "AVAILABLE"):
        problems.append("not offered in this region")
    if availability.get("authorizationStatus") not in (None, "AUTHORIZED"):
        problems.append("not authorized for this account")
    if availability.get("entitlementAvailability") not in (None, "AVAILABLE"):
        problems.append("model access not granted")
    agreement = availability.get("agreementAvailability") or {}
    if agreement.get("status") == "ERROR":
        problems.append(f"the AWS Marketplace subscription failed: {agreement.get('errorMessage') or 'no details'}")
    return "; ".join(problems)


def _subscription_note(availability: dict) -> str:
    """The AWS Marketplace subscription of a model sold through it (e.g. Claude), when not active.

    Reported as a note: models were seen working while the status said NOT_AVAILABLE. Running the model
    once in the Bedrock console made it AVAILABLE; whether a call from DocRouter does too is not known.
    """
    status = (availability.get("agreementAvailability") or {}).get("status")
    if status == "PENDING":
        return "the AWS Marketplace subscription is being set up (agreement status PENDING)"
    if status == "NOT_AVAILABLE":
        return "the AWS Marketplace subscription is not active (agreement status NOT_AVAILABLE)"
    return ""


async def _check_bedrock(analytiq_client, region: str, scope: str, models: list[str]) -> list[dict]:
    """One line for the callable models, one line per model that cannot be called."""
    aws_client = await ad.aws.get_aws_client_async(analytiq_client, region_name=region)
    failures: list[dict] = []
    notes: list[dict] = []
    callable_models: list[str] = []
    async with aws_client.client("bedrock") as bedrock:
        profiles: set[str] = set()
        if any(ad.llm.bedrock_invoke_id(m, region, scope) != m for m in models):
            token = None
            while True:
                kwargs = {"typeEquals": "SYSTEM_DEFINED", "maxResults": 1000}
                if token:
                    kwargs["nextToken"] = token
                page = await bedrock.list_inference_profiles(**kwargs)
                profiles.update(p.get("inferenceProfileId", "") for p in page.get("inferenceProfileSummaries", []))
                token = page.get("nextToken")
                if not token:
                    break
        for model in models:
            invoke_id = ad.llm.bedrock_invoke_id(model, region, scope)
            name = f"Bedrock {model}"
            uses_profile = invoke_id != model
            if uses_profile and invoke_id not in profiles:
                failures.append(_result(
                    name, False, f"the inference profile {invoke_id} cannot be called from {region}",
                    "Use a Bedrock region where it is offered, or the other Bedrock scope (global or geo), in "
                    "System > AWS; or disable the model.",
                ))
                continue
            try:
                availability = await bedrock.get_foundation_model_availability(modelId=model)
            except Exception as e:
                failures.append(_failure(name, e, f"{model}: "))
                continue
            problem = _availability_problem(availability, need_region=not uses_profile)
            if problem:
                failures.append(_result(
                    name, False, f"{model} in {region}: {problem}",
                    "Grant model access in the Bedrock console (Model access) for this account and region, or "
                    "disable the model.",
                ))
            else:
                callable_models.append(f"{model} as {invoke_id}" if uses_profile else model)
                note = _subscription_note(availability)
                if note:
                    notes.append(_result(
                        name, True, f"{model}: {note}",
                        "Run the model once in the Bedrock console (Playground) with this AWS account.",
                        status="warning",
                    ))
    results = []
    if callable_models:
        results.append(_result(
            "Bedrock", True,
            f"{len(callable_models)} model(s) callable from {region} ({scope} scope): {', '.join(callable_models)}",
        ))
    return results + failures + notes


async def _run(name: str, step: Callable[[], Awaitable[dict]]) -> dict:
    try:
        return await _timed(step())
    except asyncio.TimeoutError:
        return _result(name, False, f"no answer within {CHECK_TIMEOUT_SECS:.0f} s",
                       "Check outbound HTTPS access to AWS from this machine.")
    except Exception as e:
        return _failure(name, e)


async def run_setup_check(analytiq_client, *, ses_sender: str | None = None, save: bool = True) -> dict:
    """Run the checks; ``ses_sender``: the SES sender address when email is sent with SES.

    Returns ``{"checked_at", "bucket", "ok", "regions", "checks": [{"name", "service", "status", "detail", "fix"}]}``
    (service: credentials, s3, textract, ses or bedrock)
    (status ``ok``, ``warning``, ``failed`` or ``skipped``).
    """
    checks: list[dict] = []
    regions = await ad.aws.get_regions(analytiq_client, lookup=False)
    bucket = await ad.aws.get_s3_bucket_name(analytiq_client)

    aws_client = None
    try:
        aws_client = await _timed(ad.aws.get_aws_client_async(analytiq_client, region_name=regions["region"]))
        checks.append(await _run("Credentials", lambda: _check_credentials(aws_client)))
    except Exception as e:
        checks.append(_failure("Credentials", e))
    # Signed in (an identity was found), even if not as intended: the other checks still say what works.
    credentials_ok = bool(checks[-1].pop("_signed_in", False))

    bucket_region = None
    if not bucket:
        checks.append(_result("Bucket", False, "no S3 bucket configured", "Set AWS_S3_BUCKET_NAME in the install's environment."))
    elif not credentials_ok:
        checks.append(_result("Bucket", False, "skipped: no working credentials", status="skipped"))
    else:
        try:
            bucket_results, bucket_region = await _timed(
                _check_bucket(analytiq_client, aws_client, bucket, regions["region"])
            )
            checks.extend(bucket_results)
        except asyncio.TimeoutError:
            checks.append(_result("Bucket", False, f"no answer within {CHECK_TIMEOUT_SECS:.0f} s"))
        except Exception as e:
            checks.append(_failure("Bucket", e))

    # Documents in the S3 blob store (docs/blob_storage_backend_plan.md): the app writes, reads and
    # deletes under <env>/ in AWS_S3_BUCKET_NAME.
    if ad.blobstore.configured_backend() == "s3":
        if not credentials_ok:
            checks.append(_result("Bucket blob store", False, "skipped: no working credentials", status="skipped"))
        else:
            checks.append(await _run("Bucket blob store", lambda: _check_blob_store(analytiq_client)))

    if not credentials_ok:
        checks.append(_result("Textract", False, "skipped: no working credentials", status="skipped"))
    else:
        textract_region = bucket_region or regions["textract"]
        checks.append(await _run("Textract", lambda: _check_textract(analytiq_client, textract_region)))

    if ses_sender:
        if credentials_ok:
            checks.append(await _run("Amazon SES", lambda: _check_ses(analytiq_client, regions["ses"], ses_sender)))
        else:
            checks.append(_result("Amazon SES", False, "skipped: no working credentials", status="skipped"))

    bedrock_models = await _enabled_bedrock_models(analytiq_client)
    if bedrock_models:
        if not credentials_ok:
            checks.append(_result("Bedrock", False, "skipped: no working credentials", status="skipped"))
        else:
            try:
                checks.extend(await _timed(_check_bedrock(
                    analytiq_client, regions["bedrock"], regions["bedrock_scope"], bedrock_models
                )))
            except asyncio.TimeoutError:
                checks.append(_result("Bedrock", False, f"no answer within {CHECK_TIMEOUT_SECS:.0f} s"))
            except Exception as e:
                checks.append(_failure("Bedrock", e))

    if bucket_region:
        regions = {**regions, "s3": bucket_region, "textract": bucket_region, "bucket_region": bucket_region}
    result = {
        "checked_at": datetime.now(UTC),
        "bucket": bucket,
        "ok": all(c["status"] in ("ok", "warning") for c in checks),
        "regions": regions,
        "checks": checks,
    }
    if save:
        db = ad.common.get_async_db(analytiq_client)
        await db.cloud_config.update_one({"type": "aws"}, {"$set": {"setup_check": result}})
    return result


async def _enabled_bedrock_models(analytiq_client) -> list[str]:
    """Enabled catalog models of the Bedrock provider, when that provider is enabled."""
    db = ad.common.get_async_db(analytiq_client)
    provider = await db.llm_providers.find_one({"litellm_provider": "bedrock", "enabled": True})
    if not provider:
        return []
    return [m for m in (provider.get("litellm_models_enabled") or []) if ad.llm.is_bedrock_catalog_model(m)]


async def get_last_setup_check(analytiq_client) -> dict | None:
    db = ad.common.get_async_db(analytiq_client)
    doc = await db.cloud_config.find_one({"type": "aws"}, {"setup_check": 1})
    return (doc or {}).get("setup_check")


def log_setup_check(result: dict) -> None:
    """One log line per check (startup)."""
    for c in result["checks"]:
        line = f"AWS setup check: {c['name']}: {c['status']}: {c['detail']}" + (f" Fix: {c['fix']}" if c["fix"] else "")
        if c["status"] == "failed":
            logger.warning(line)
        else:
            logger.info(line)
