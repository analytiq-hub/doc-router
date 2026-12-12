"""
Unified **deployment-wide** cloud credentials in ``cloud_config`` with ``type`` discriminator.

At most one active document per ``type`` for the whole site (not per end user).

- ``type: "aws"`` — encrypted keys, ``s3_bucket_name`` (same shape as legacy ``aws_config``), and the optional
  ``region``, ``bedrock_region``, ``bedrock_scope`` (``analytiq_data/aws/regions.py``).
- ``type: "gcp"`` — encrypted ``service_account_json`` (Vertex).
- ``type: "azure"`` — encrypted Entra fields plus plaintext ``api_base`` (Foundry endpoint URL).
- ``type: "smtp"`` — outbound email server: ``host``, ``port``, ``username``, encrypted ``password``,
  ``from_email``, ``security`` (``starttls`` | ``ssl`` | ``none``). See ``app/email_transport.py``.
"""

import json
import logging
import os
from typing import Optional

import analytiq_data as ad

logger = logging.getLogger(__name__)

TYPE_AWS = "aws"
TYPE_GCP = "gcp"
TYPE_AZURE = "azure"
TYPE_SMTP = "smtp"

SMTP_SECURITY_VALUES = ("starttls", "ssl", "none")
SMTP_DEFAULT_PORT = 587  # EC2 blocks outbound port 25 by default


async def get_aws_config_dict(analytiq_client) -> dict:
    """
    Return AWS keys and bucket for Textract, S3, Bedrock, etc.

    Prefers ``cloud_config`` with ``type`` aws; falls back to legacy ``aws_config``.
    """
    db = analytiq_client.mongodb_async[analytiq_client.env]

    doc = await db.cloud_config.find_one({"type": TYPE_AWS})
    if not doc:
        doc = await db.aws_config.find_one()

    access_key_id = ""
    secret_access_key = ""
    if doc:
        access_key_id = ad.crypto.decrypt_secret(doc.get("access_key_id", "") or "")
        secret_access_key = ad.crypto.decrypt_secret(doc.get("secret_access_key", "") or "")

    return {
        "aws_access_key_id": access_key_id,
        "aws_secret_access_key": secret_access_key,
        "s3_bucket_name": doc.get("s3_bucket_name") if doc else None,
        # Regions (analytiq_data/aws/regions.py); empty: the defaults.
        "region": (doc.get("region") or "") if doc else "",
        "bedrock_region": (doc.get("bedrock_region") or "") if doc else "",
        "bedrock_scope": (doc.get("bedrock_scope") or "") if doc else "",
    }


async def get_gcp_service_account_json(analytiq_client) -> str:
    """
    Decrypted service account JSON for Vertex AI, or empty string.

    Prefers ``cloud_config`` with ``type`` gcp; falls back to legacy ``llm_providers`` vertex_ai token.
    """
    db = analytiq_client.mongodb_async[analytiq_client.env]

    doc = await db.cloud_config.find_one({"type": TYPE_GCP})
    if doc and doc.get("service_account_json"):
        try:
            return ad.crypto.decrypt_secret(doc["service_account_json"])
        except Exception as e:
            logger.warning(f"Failed to decrypt GCP service_account_json: {e}")
            return ""

    provider = await db.llm_providers.find_one({"litellm_provider": "vertex_ai"})
    if provider and provider.get("token"):
        try:
            return ad.crypto.decrypt_secret(provider["token"])
        except Exception as e:
            logger.warning(f"Failed to decrypt legacy vertex_ai llm_providers token: {e}")
            return ""

    return ""


async def gcp_credentials_configured(db) -> bool:
    """True if a non-empty GCP Vertex credential exists (cloud_config or legacy llm_providers)."""
    doc = await db.cloud_config.find_one({"type": TYPE_GCP})
    if doc and doc.get("service_account_json"):
        return True
    provider = await db.llm_providers.find_one({"litellm_provider": "vertex_ai"})
    return bool(provider and provider.get("token"))


async def get_vertex_project_and_location(analytiq_client) -> tuple[str, str]:
    """(vertex_project, vertex_location) from stored GCP JSON."""
    vertex_location = os.getenv("VERTEX_AI_LOCATION", "global")
    raw = await get_gcp_service_account_json(analytiq_client)
    if not raw:
        return "", vertex_location
    try:
        credentials = json.loads(raw)
        vertex_project = credentials.get("project_id", "") or ""
    except Exception:
        vertex_project = ""
    return vertex_project, vertex_location


async def get_azure_service_principal_dict(analytiq_client) -> dict:
    """
    Decrypted Microsoft Entra (Azure AD) service principal fields for Foundry / Azure AI, or empty strings.

    Keys: ``tenant_id``, ``client_id``, ``client_secret``, ``api_base``.

    ``api_base`` is stored in MongoDB as plaintext (not encrypted). If unset in ``cloud_config``,
    falls back to ``AZURE_API_BASE`` in the process environment.
    """
    db = analytiq_client.mongodb_async[analytiq_client.env]
    doc = await db.cloud_config.find_one({"type": TYPE_AZURE})
    if not doc:
        api_base_fallback = (os.getenv("AZURE_API_BASE") or "").strip()
        return {
            "tenant_id": "",
            "client_id": "",
            "client_secret": "",
            "api_base": api_base_fallback,
        }

    def _dec(field: str) -> str:
        raw = doc.get(field) or ""
        if not raw:
            return ""
        try:
            return ad.crypto.decrypt_secret(raw)
        except Exception as e:
            logger.warning(f"Failed to decrypt Azure cloud_config field {field}: {e}")
            return ""

    api_base = (doc.get("api_base") or "").strip()
    if not api_base:
        api_base = (os.getenv("AZURE_API_BASE") or "").strip()

    return {
        "tenant_id": _dec("tenant_id"),
        "client_id": _dec("client_id"),
        "client_secret": _dec("client_secret"),
        "api_base": api_base,
    }


async def azure_service_principal_configured(db) -> bool:
    """True if non-empty Azure service principal credentials and ``api_base`` exist in ``cloud_config``."""
    doc = await db.cloud_config.find_one({"type": TYPE_AZURE})
    if not doc:
        return False
    for key in ("tenant_id", "client_id", "client_secret"):
        if not doc.get(key):
            return False
    if not (doc.get("api_base") or "").strip():
        return False
    return True


def _smtp_env_seed() -> dict | None:
    """SMTP settings from ``SMTP_*`` env vars, or None when ``SMTP_HOST`` is unset."""
    host = (os.getenv("SMTP_HOST") or "").strip()
    if not host:
        return None
    try:
        port = int(os.getenv("SMTP_PORT") or SMTP_DEFAULT_PORT)
    except ValueError:
        port = SMTP_DEFAULT_PORT
    security = (os.getenv("SMTP_SECURITY") or "starttls").strip().lower()
    if security not in SMTP_SECURITY_VALUES:
        security = "starttls"
    return {
        "host": host,
        "port": port,
        "username": (os.getenv("SMTP_USER") or "").strip(),
        "password": os.getenv("SMTP_PASSWORD") or "",
        "from_email": (os.getenv("SMTP_FROM") or "").strip(),
        "security": security,
    }


async def get_smtp_config(analytiq_client) -> dict | None:
    """Decrypted SMTP settings, or None when none are configured.

    Precedence: the ``cloud_config`` document wins once it exists (settings saved in the UI);
    ``SMTP_*`` env vars only **seed** it when there is none, so later env edits do not override
    what an admin saved.
    """
    db = analytiq_client.mongodb_async[analytiq_client.env]
    doc = await db.cloud_config.find_one({"type": TYPE_SMTP})
    if doc is None:
        seed = _smtp_env_seed()
        if seed is None:
            return None
        await save_smtp_config(db, seed, password=seed["password"])
        logger.info(f"Seeded SMTP settings from SMTP_* env vars (host {seed['host']})")
        doc = await db.cloud_config.find_one({"type": TYPE_SMTP})
        if doc is None:
            return None
    elif _smtp_env_seed() is not None:
        logger.debug("SMTP_* env vars ignored: SMTP settings are stored in the database")

    password = ""
    if doc.get("password"):
        try:
            password = ad.crypto.decrypt_secret(doc["password"])
        except Exception as e:
            logger.warning(f"Failed to decrypt SMTP password: {e}")
    return {
        "host": doc.get("host") or "",
        "port": int(doc.get("port") or SMTP_DEFAULT_PORT),
        "username": doc.get("username") or "",
        "password": password,
        "from_email": doc.get("from_email") or "",
        "security": doc.get("security") or "starttls",
    }


async def save_smtp_config(db, fields: dict, *, password: str | None) -> None:
    """Create or replace the SMTP settings.

    ``password``: the new password (``""`` clears it), or None to keep the stored one.
    """
    update = {
        "type": TYPE_SMTP,
        "host": fields["host"].strip(),
        "port": int(fields.get("port") or SMTP_DEFAULT_PORT),
        "username": (fields.get("username") or "").strip(),
        "from_email": (fields.get("from_email") or "").strip(),
        "security": fields.get("security") or "starttls",
    }
    if password is not None:
        update["password"] = ad.crypto.encrypt_secret(password) if password else ""
    await db.cloud_config.update_one({"type": TYPE_SMTP}, {"$set": update}, upsert=True)


async def delete_smtp_config(db) -> bool:
    return (await db.cloud_config.delete_one({"type": TYPE_SMTP})).deleted_count > 0
