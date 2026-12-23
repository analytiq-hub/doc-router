"""The install's blob store, from its settings (docs/blob_storage_backend_plan.md).

::

    BLOB_BACKEND=s3|local     unset: s3 when AWS_S3_BUCKET_NAME is set, else no store
    AWS_S3_BUCKET_NAME=...    s3
    AWS_S3_SSE=...            s3: encryption of every write (empty: the bucket's default), with
                              AWS_S3_SSE_KMS_KEY_ID for a required KMS key
    LOCAL_BLOB_ROOT=...       local

The S3 store opens its clients through ``analytiq_data/aws`` (the stored AWS configuration or
the instance role, in the bucket's region). ``S3_ENDPOINT_URL`` points it at another S3 endpoint;
it is for the tests (a moto server), not offered to users.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import AsyncIterator
from typing import Any

from .base import BlobStore, BlobStoreError
from .local import LocalBlobStore
from .s3 import S3BlobStore

logger = logging.getLogger(__name__)

BACKENDS = ("s3", "local")


def configured_backend(env: dict[str, str] | None = None) -> str | None:
    """``s3``, ``local`` or None (no store configured)."""
    env = os.environ if env is None else env
    backend = (env.get("BLOB_BACKEND") or "").strip().lower()
    if backend:
        if backend not in BACKENDS:
            raise BlobStoreError(f"BLOB_BACKEND={backend!r}: use s3 or local")
        return backend
    return "s3" if (env.get("AWS_S3_BUCKET_NAME") or "").strip() else None


def make_local_store(root: str | None = None, env_name: str | None = None) -> LocalBlobStore:
    root = (root if root is not None else os.environ.get("LOCAL_BLOB_ROOT", "")).strip()
    if not root:
        raise BlobStoreError("BLOB_BACKEND=local needs LOCAL_BLOB_ROOT")
    return LocalBlobStore(root, env_name if env_name is not None else os.environ.get("ENV", "dev"))


def make_s3_store(
    analytiq_client: Any,
    bucket: str | None = None,
    env_name: str | None = None,
    encryption: dict[str, str] | None = None,
) -> S3BlobStore:
    bucket = (bucket if bucket is not None else os.environ.get("AWS_S3_BUCKET_NAME", "")).strip()
    endpoint = (os.environ.get("S3_ENDPOINT_URL") or "").strip()

    @contextlib.asynccontextmanager
    async def open_client() -> AsyncIterator[Any]:
        if endpoint:  # the tests' moto server
            import aiobotocore.session

            session = aiobotocore.session.get_session()
            async with session.create_client(
                "s3",
                endpoint_url=endpoint,
                region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
            ) as s3:
                yield s3
            return
        import analytiq_data as ad

        aws_client = await ad.aws.get_aws_client_for(analytiq_client, "s3")
        await aws_client.refresh_credentials()
        async with aws_client.client("s3") as s3:
            yield s3

    return S3BlobStore(
        open_client,
        bucket,
        env_name if env_name is not None else os.environ.get("ENV", "dev"),
        encryption=_encryption() if encryption is None else encryption,
    )


def _encryption() -> dict[str, str]:
    from analytiq_data.aws.s3_encryption import s3_encryption_kwargs

    return s3_encryption_kwargs()


def make_blob_store(analytiq_client: Any) -> BlobStore | None:
    """The configured store, or None when none is configured."""
    backend = configured_backend()
    if backend == "local":
        return make_local_store()
    if backend == "s3":
        return make_s3_store(analytiq_client)
    return None


def describe_configured_store() -> str:
    """What the startup log says about the store, without opening anything."""
    try:
        backend = configured_backend()
        env_name = os.environ.get("ENV", "dev")
        if backend == "local":
            return make_local_store(env_name=env_name).describe()
        if backend == "s3":
            from .base import env_segment

            return f"s3://{os.environ.get('AWS_S3_BUCKET_NAME', '').strip()}/{env_segment(env_name)}/"
        return "not configured (set AWS_S3_BUCKET_NAME, or BLOB_BACKEND=local and LOCAL_BLOB_ROOT)"
    except BlobStoreError as e:
        return f"misconfigured: {e}"
