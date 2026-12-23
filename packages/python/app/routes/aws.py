# aws.py

# Standard library imports
import re
from datetime import datetime, UTC
from typing import Literal, Optional

from pydantic import BaseModel

import logging

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException

# Local imports
import analytiq_data as ad
from app.auth import get_admin_user
from app.models import User

logger = logging.getLogger(__name__)

aws_router = APIRouter(tags=["account/aws"])

# AWS models
class AWSConfig(BaseModel):
    #: "access_keys": an IAM user's keys; "instance_role": the IAM role from the environment (default
    #: credential chain: EC2 instance profile, EKS Pod Identity or IRSA, AWS profile), stored keys are removed. Omitted (older clients): keys given means
    #: access_keys, both empty means instance_role.
    credentials: Optional[Literal["access_keys", "instance_role"]] = None
    access_key_id: str = ""
    #: With access_keys: empty keeps the stored secret, if the Access Key ID is the stored one.
    secret_access_key: str = ""
    #: Ignored: the bucket is the install's, AWS_S3_BUCKET_NAME (docs/blob_storage_backend_plan.md).
    #: Accepted so older clients that still send it keep working.
    s3_bucket_name: Optional[str] = None
    #: SES, and the default for bedrock_region. Empty: AWS_REGION (on the AMI, the instance's region),
    #: else us-east-1. S3 and Textract always use the bucket's region.
    region: str = ""
    #: Bedrock calls. Empty: AWS_BEDROCK_REGION, else region.
    bedrock_region: str = ""
    #: Which Bedrock inference profiles to call: "global" or "geo". Empty: AWS_BEDROCK_SCOPE, else global.
    bedrock_scope: str = ""

# AWS management endpoints
@aws_router.post("/v0/account/aws_config")
async def create_aws_config(
    config: AWSConfig,
    current_user: User = Depends(get_admin_user)
):
    """Create or update AWS configuration (admin only).

    ``credentials="access_keys"``: an IAM user's keys (stored encrypted); an empty secret keeps the stored
    one when the Access Key ID is unchanged, so the regions can be edited without re-entering the
    secret. The bucket is not stored: it is AWS_S3_BUCKET_NAME, where the documents are. ``credentials="instance_role"``: the default AWS credential chain, i.e. the EC2 instance's
    IAM role on the AWS Marketplace AMI; stored keys are removed.
    """
    db = ad.common.get_async_db()
    access_key_id = (config.access_key_id or "").strip()
    secret_access_key = (config.secret_access_key or "").strip()
    region = (config.region or "").strip()
    bedrock_region = (config.bedrock_region or "").strip()
    bedrock_scope = (config.bedrock_scope or "").strip()
    for name, value in (("Region", region), ("Bedrock region", bedrock_region)):
        if value and not ad.aws.is_valid_region(value):
            raise HTTPException(status_code=400, detail=f"{name} '{value}' is not an AWS region name (e.g. eu-west-1)")
    if bedrock_scope and bedrock_scope not in ad.aws.BEDROCK_SCOPES:
        raise HTTPException(status_code=400, detail="Bedrock scope must be 'global' or 'geo'")
    regions = {"region": region, "bedrock_region": bedrock_region, "bedrock_scope": bedrock_scope}
    regions_set = {k: v for k, v in regions.items() if v}
    regions_unset = {k: "" for k, v in regions.items() if not v}

    mode = config.credentials or ("access_keys" if access_key_id or secret_access_key else "instance_role")
    if mode == "instance_role":
        update = {
            "$set": {"type": "aws", **regions_set, "created_at": datetime.now(UTC)},
            "$unset": {"user_id": "", "access_key_id": "", "secret_access_key": "", "s3_bucket_name": "", **regions_unset},
        }
        await db.cloud_config.update_one({"type": "aws"}, update, upsert=True)
        return {"message": "AWS configuration saved successfully"}

    if not access_key_id:
        raise HTTPException(status_code=400, detail="Enter the Access Key ID, or choose the IAM role from the environment")
    # Validate AWS Access Key ID format
    if not re.match(r'^[A-Z0-9]{20}$', access_key_id):
        raise HTTPException(
            status_code=400,
            detail="Invalid AWS Access Key ID format. Must be 20 characters long and contain only uppercase letters and numbers."
        )
    if secret_access_key:
        # Validate AWS Secret Access Key format
        if not re.match(r'^[A-Za-z0-9+/]{40}$', secret_access_key):
            raise HTTPException(
                status_code=400,
                detail="Invalid AWS Secret Access Key format. Must be 40 characters long and contain only letters, numbers, and +/."
            )
        secret_ciphertext = ad.crypto.encrypt_secret(secret_access_key)
    else:
        # Keep the stored secret, but only with the same Access Key ID (a new key needs its own secret).
        stored = await db.cloud_config.find_one({"type": "aws"}) or await db.aws_config.find_one() or {}
        stored_key = ad.crypto.decrypt_secret(stored.get("access_key_id") or "")
        if not stored.get("secret_access_key") or stored_key != access_key_id:
            raise HTTPException(
                status_code=400,
                detail="Enter the Secret Access Key for this Access Key ID"
            )
        secret_ciphertext = stored["secret_access_key"]

    update = {
        "$set": {
            "type": "aws",
            "access_key_id": ad.crypto.encrypt_secret(access_key_id),
            "secret_access_key": secret_ciphertext,
            **regions_set,
            "created_at": datetime.now(UTC),
        },
        "$unset": {"user_id": "", "s3_bucket_name": "", **regions_unset},
    }

    await db.cloud_config.update_one({"type": "aws"}, update, upsert=True)

    return {"message": "AWS configuration saved successfully"}

@aws_router.get("/v0/account/aws_config")
async def get_aws_config(current_user: User = Depends(get_admin_user)):
    """Get AWS configuration (admin only). Access Key ID is returned in full; secret is never returned."""
    db = ad.common.get_async_db()
    config = await db.cloud_config.find_one({"type": "aws"})
    if not config:
        config = await db.aws_config.find_one()
    if not config:
        raise HTTPException(status_code=404, detail="AWS configuration not found")

    access_key = ad.crypto.decrypt_secret(config.get("access_key_id") or "")
    analytiq_client = ad.common.get_analytiq_client()
    bucket = await ad.aws.get_s3_bucket_name(analytiq_client)
    try:
        effective = await ad.aws.get_regions(analytiq_client, lookup=False)
        # The bucket's region is cached in memory only (gone after a restart): use the one the last setup
        # check found, if that check was for the same bucket.
        last = config.get("setup_check") or {}
        found = (last.get("regions") or {}).get("bucket_region")
        if effective.get("bucket_region") is None and found and last.get("bucket") == bucket:
            ad.aws.remember_bucket_region(analytiq_client, last["bucket"], found)
            effective = await ad.aws.get_regions(analytiq_client, lookup=False)
    except Exception as e:  # never block reading the settings
        logger.warning(f"Could not resolve AWS regions: {e}")
        effective = ad.aws.resolve_regions(config, None, ad.aws.env_defaults())
    # Access Key ID is shown in full (admin UI). Do not decrypt or return the secret access key.
    return {
        "access_key_id": access_key,
        "secret_access_key": "•" * 40 if access_key else "",
        # The install's bucket (AWS_S3_BUCKET_NAME), where documents are stored: not editable here.
        "s3_bucket_name": bucket,
        # "access_keys": stored IAM user keys; "instance_role": the default chain (EC2 instance role)
        "credentials": "access_keys" if access_key else "instance_role",
        # Stored settings ("" = default) and the regions in use (S3/Textract: the bucket's region).
        "region": config.get("region") or "",
        "bedrock_region": config.get("bedrock_region") or "",
        "bedrock_scope": config.get("bedrock_scope") or "",
        "effective_regions": effective,
        # Last "Check AWS setup" result (button, after saving, at startup); null if never run.
        "setup_check": config.get("setup_check"),
    }

@aws_router.delete("/v0/account/aws_config")
async def delete_aws_config(current_user: User = Depends(get_admin_user)):
    """Delete AWS configuration (admin only)"""
    db = ad.common.get_async_db()
    result = await db.cloud_config.delete_many({"type": "aws"})
    deleted = result.deleted_count
    if deleted == 0:
        legacy = await db.aws_config.find_one()
        if legacy:
            await db.aws_config.delete_one({"_id": legacy["_id"]})
            deleted = 1
    if deleted == 0:
        raise HTTPException(status_code=404, detail="AWS configuration not found")
    return {"message": "AWS configuration deleted successfully"}


@aws_router.post("/v0/account/aws_config/check")
async def check_aws_config(current_user: User = Depends(get_admin_user)):
    """Check AWS setup (admin only): credentials, bucket, Textract, and SES when email is sent with SES.
    One line per check: OK, or the problem and the fix. The result is stored with the AWS configuration."""
    analytiq_client = ad.common.get_analytiq_client()
    return await ad.aws.run_setup_check(analytiq_client, ses_sender=await _ses_sender(analytiq_client))


async def _ses_sender(analytiq_client) -> str | None:
    """The SES sender address when email is sent with Amazon SES, else None."""
    from app import email_transport

    if await email_transport.get_email_transport(analytiq_client) == "ses":
        return email_transport.ses_from_email() or None
    return None


async def run_startup_setup_check(analytiq_client) -> None:
    """At startup, when AWS is configured: run the setup check and log one line per check."""
    try:
        if not await ad.aws.get_s3_bucket_name(analytiq_client):
            return
        result = await ad.aws.run_setup_check(analytiq_client, ses_sender=await _ses_sender(analytiq_client))
        ad.aws.log_setup_check(result)
    except Exception as e:
        logger.warning(f"AWS setup check at startup failed: {e}")
