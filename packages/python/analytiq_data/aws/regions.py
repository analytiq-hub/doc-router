"""AWS regions per service (docs/aws_region_support_plan.md, section 1).

Settings, with the AWS configuration (``cloud_config`` type aws, System > AWS):

- ``region``: SES, and the default for ``bedrock_region``. Unset: ``AWS_REGION`` (on the AMI, firstboot
  writes the instance's region there), else ``us-east-1``.
- ``bedrock_region``: Bedrock calls. Unset: ``AWS_BEDROCK_REGION``, else ``region``.
- ``bedrock_scope``: ``global`` or ``geo``: which Bedrock inference profiles to call (used by the Bedrock
  model IDs, phase 2). Unset: ``AWS_BEDROCK_SCOPE``, else ``global``.

The environment variables are deployment defaults (Helm values, the AMI's ``override.env``, the
CloudFormation template); a value saved in System > AWS takes precedence.

S3 and Textract always run in the **bucket's region** (``GetBucketLocation``), so the bucket and Textract
can never be in different regions; there is no Textract setting.

``resolve_regions()`` is pure; ``get_regions()`` reads the settings and the bucket's region (cached).
``get_aws_client_for(analytiq_client, service)`` returns the shared AWS client for the service's region.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time

import analytiq_data as ad

logger = logging.getLogger(__name__)

__all__ = [
    "BEDROCK_SCOPES",
    "DEFAULT_REGION",
    "bucket_region_from_location",
    "default_region",
    "env_defaults",
    "get_aws_client_for",
    "get_bucket_region",
    "get_regions",
    "is_valid_region",
    "resolve_regions",
]

DEFAULT_REGION = "us-east-1"
BEDROCK_SCOPES = ("global", "geo")
_REGION_RE = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d+$")  # us-east-1, eu-central-2, us-gov-west-1

# Bucket regions do not change: cached per (env, bucket) for the process. A failed lookup is retried
# after _BUCKET_RETRY_SECS (the bucket may not exist yet, or the role may lack the permission).
_bucket_regions: dict[tuple[str, str], str] = {}
_bucket_region_failed_at: dict[tuple[str, str], float] = {}
_BUCKET_RETRY_SECS = 60.0
_bucket_region_lock = asyncio.Lock()


def is_valid_region(region: str) -> bool:
    return bool(_REGION_RE.match(region or ""))


def default_region() -> str:
    """``AWS_REGION`` / ``AWS_DEFAULT_REGION`` when valid, else ``us-east-1``."""
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        value = (os.getenv(name) or "").strip()
        if is_valid_region(value):
            return value
    return DEFAULT_REGION


def env_defaults() -> dict:
    """Deployment defaults from the environment: ``region``, ``bedrock_region``, ``bedrock_scope``
    (empty when unset or invalid)."""
    bedrock_region = (os.getenv("AWS_BEDROCK_REGION") or "").strip()
    scope = (os.getenv("AWS_BEDROCK_SCOPE") or "").strip().lower()
    return {
        "region": default_region(),
        "bedrock_region": bedrock_region if is_valid_region(bedrock_region) else "",
        "bedrock_scope": scope if scope in BEDROCK_SCOPES else "",
    }


def bucket_region_from_location(location_constraint: str | None) -> str:
    """The region from a ``GetBucketLocation`` answer: empty means us-east-1, ``EU`` is eu-west-1."""
    if not location_constraint:
        return "us-east-1"
    if location_constraint == "EU":
        return "eu-west-1"
    return location_constraint


def resolve_regions(config: dict, bucket_region: str | None, defaults: dict | None = None) -> dict:
    """The region per service, from the AWS settings, the deployment defaults (``env_defaults()``:
    ``region``, ``bedrock_region``, ``bedrock_scope``) and the bucket's region (None: not known).

    Returns ``{"region", "s3", "textract", "ses", "bedrock", "bedrock_scope"}``.
    """
    defaults = defaults or {}
    region = (config.get("region") or "").strip() or defaults.get("region") or DEFAULT_REGION
    bedrock = (config.get("bedrock_region") or "").strip() or defaults.get("bedrock_region") or region
    scope = (config.get("bedrock_scope") or "").strip() or defaults.get("bedrock_scope") or ""
    storage = bucket_region or region
    return {
        "region": region,
        "s3": storage,
        "textract": storage,
        "ses": region,
        "bedrock": bedrock,
        "bedrock_scope": scope if scope in BEDROCK_SCOPES else "global",
    }


async def get_bucket_region(
    analytiq_client, bucket: str | None, fallback: str, *, lookup: bool = True
) -> str | None:
    """The bucket's region (``GetBucketLocation``, cached), or None if it cannot be found.
    ``lookup=False``: only a cached answer (no AWS call)."""
    if not bucket:
        return None
    key = (analytiq_client.env, bucket)
    if key in _bucket_regions:
        return _bucket_regions[key]
    if not lookup:
        return None
    if time.monotonic() - _bucket_region_failed_at.get(key, -1e9) < _BUCKET_RETRY_SECS:
        return None
    async with _bucket_region_lock:
        if key in _bucket_regions:
            return _bucket_regions[key]
        try:
            # GetBucketLocation answers from any region.
            aws_client = await ad.aws.get_aws_client_async(analytiq_client, region_name=fallback)
            async with aws_client.client("s3") as s3:
                response = await s3.get_bucket_location(Bucket=bucket)
            region = bucket_region_from_location(response.get("LocationConstraint"))
        except Exception as e:
            logger.warning(f"Could not find the region of bucket {bucket} (using {fallback}): {e}")
            _bucket_region_failed_at[key] = time.monotonic()
            return None
        _bucket_regions[key] = region
        logger.info(f"Bucket {bucket} is in {region}: S3 and Textract run there")
        return region


async def get_regions(analytiq_client, *, lookup: bool = True) -> dict:
    """The region per service for this deployment (see ``resolve_regions``), plus ``bucket_region``
    (None while not known). ``lookup=False``: no AWS call (the bucket's region only if cached)."""
    config = await ad.cloud.get_aws_config_dict(analytiq_client)
    defaults = env_defaults()
    region = resolve_regions(config, None, defaults)["region"]
    bucket = await ad.aws.get_s3_bucket_name(analytiq_client)
    bucket_region = await get_bucket_region(analytiq_client, bucket, region, lookup=lookup)
    return {**resolve_regions(config, bucket_region, defaults), "bucket_region": bucket_region}


async def get_aws_client_for(analytiq_client, service: str):
    """The shared AWS client for a service (``s3``, ``textract``, ``ses``, ``bedrock``) in its region."""
    regions = await get_regions(analytiq_client)
    return await ad.aws.get_aws_client_async(analytiq_client, region_name=regions[service])
