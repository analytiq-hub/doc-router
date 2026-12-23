"""The S3 blob store (docs/blob_storage_backend_plan.md), after doc-router-delta's ``s3.py``.

Files go to the install's bucket (``AWS_S3_BUCKET_NAME``) under ``<env>/``; the store refuses
keys outside it. The store moves bytes only (what is known of a file is its ``blobs`` row). Each
upload carries ``ChecksumSHA256``, so S3 checks the bytes on arrival and keeps the checksum, which
``sha256`` reads back without downloading. Writes are encrypted as ``AWS_S3_SSE`` and ``AWS_S3_SSE_KMS_KEY_ID`` say
(``ad.aws.s3_encryption_kwargs``; empty: the bucket's default).

The store does not hold a client: ``open_client`` opens one per operation (an async context
manager), so the app's AWS credentials and their refresh stay in ``analytiq_data/aws``.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any, AsyncContextManager

from botocore.exceptions import ClientError

from .base import BlobInfo, BlobNotFoundError, BlobStoreError, KeyedStore, sha256_hex

logger = logging.getLogger(__name__)

_DELETE_BATCH = 1000
_NOT_FOUND = {"NoSuchKey", "404", "NotFound"}


class S3BlobStore(KeyedStore):
    """One bucket's files under ``<env>/``."""

    backend = "s3"

    def __init__(
        self,
        open_client: Callable[[], AsyncContextManager[Any]],
        bucket: str,
        env: str,
        encryption: dict[str, str] | None = None,
    ) -> None:
        super().__init__(env)
        if not bucket:
            raise BlobStoreError("The S3 blob store needs a bucket (AWS_S3_BUCKET_NAME)")
        self._open = open_client
        self.bucket = bucket
        self._encryption = dict(encryption or {})

    def describe(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"

    # -- writing -----------------------------------------------------------------------------

    async def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> BlobInfo:
        self._check(key)
        digest = sha256_hex(data)
        kwargs: dict[str, Any] = {
            "Bucket": self.bucket,
            "Key": key,
            "Body": data,
            "ContentType": content_type or "application/octet-stream",
            "ChecksumSHA256": base64.b64encode(bytes.fromhex(digest)).decode("ascii"),
        }
        kwargs.update(self._encryption)
        try:
            async with self._open() as s3:
                await s3.put_object(**kwargs)
        except ClientError as e:
            raise BlobStoreError(f"Could not write {key}: {_code(e)}") from e
        return BlobInfo(size=len(data), sha256=digest)

    # -- reading -----------------------------------------------------------------------------

    async def get(self, key: str) -> bytes:
        self._check(key)
        try:
            async with self._open() as s3:
                response = await s3.get_object(Bucket=self.bucket, Key=key)
                async with response["Body"] as body:
                    return await body.read()
        except ClientError as e:
            if _code(e) in _NOT_FOUND:
                raise BlobNotFoundError(key) from e
            raise BlobStoreError(f"Could not read {key}: {_code(e)}") from e

    async def _head(self, key: str, **kwargs: Any) -> dict[str, Any] | None:
        self._check(key)
        try:
            async with self._open() as s3:
                return await s3.head_object(Bucket=self.bucket, Key=key, **kwargs)
        except ClientError as e:
            if _code(e) in _NOT_FOUND:
                return None
            raise BlobStoreError(f"Could not look at {key}: {_code(e)}") from e

    async def stat(self, key: str) -> BlobInfo | None:
        response = await self._head(key)
        if response is None:
            return None
        return BlobInfo(size=int(response.get("ContentLength") or 0), last_modified=response.get("LastModified"))

    async def sha256(self, key: str) -> str:
        response = await self._head(key, ChecksumMode="ENABLED")
        if response is None:
            raise BlobNotFoundError(key)
        stored = response.get("ChecksumSHA256")
        # A whole-object checksum is plain base64; a multipart one ends with "-<parts>".
        if stored and "-" not in stored:
            try:
                return base64.b64decode(stored).hex()
            except ValueError:
                pass
        h = hashlib.sha256()
        async for chunk in await self.open_stream(key):
            h.update(chunk)
        return h.hexdigest()

    async def get_range(self, key: str, start: int, end: int) -> bytes:
        self._check(key)
        try:
            async with self._open() as s3:
                response = await s3.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}")
                async with response["Body"] as body:
                    return await body.read()
        except ClientError as e:
            if _code(e) in _NOT_FOUND:
                raise BlobNotFoundError(key) from e
            raise BlobStoreError(f"Could not read {key}: {_code(e)}") from e

    async def open_stream(self, key: str, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
        self._check(key)
        stack = contextlib.AsyncExitStack()
        try:
            s3 = await stack.enter_async_context(self._open())
            response = await s3.get_object(Bucket=self.bucket, Key=key)
            body = await stack.enter_async_context(response["Body"])
        except ClientError as e:
            await stack.aclose()
            if _code(e) in _NOT_FOUND:
                raise BlobNotFoundError(key) from e
            raise BlobStoreError(f"Could not read {key}: {_code(e)}") from e
        except BaseException:
            await stack.aclose()
            raise

        async def chunks() -> AsyncIterator[bytes]:
            async with stack:
                while chunk := await body.read(chunk_size):
                    yield chunk

        return chunks()

    async def iter_keys(self, prefix: str) -> AsyncIterator[str]:
        self._check_prefix(prefix)
        async with self._open() as s3:
            paginator = s3.get_paginator("list_objects_v2")
            async for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents") or []:
                    yield obj["Key"]

    # -- deleting ----------------------------------------------------------------------------

    async def delete(self, key: str) -> None:
        self._check(key)
        try:
            async with self._open() as s3:
                await s3.delete_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if _code(e) in _NOT_FOUND:
                return
            raise BlobStoreError(f"Could not delete {key}: {_code(e)}") from e

    async def delete_prefix(self, prefix: str) -> int:
        self._check_prefix(prefix)
        deleted = 0
        try:
            async with self._open() as s3:
                paginator = s3.get_paginator("list_objects_v2")
                batch: list[dict[str, str]] = []
                async for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                    for obj in page.get("Contents") or []:
                        batch.append({"Key": obj["Key"]})
                        if len(batch) == _DELETE_BATCH:
                            deleted += await self._delete_batch(s3, batch)
                            batch = []
                if batch:
                    deleted += await self._delete_batch(s3, batch)
        except ClientError as e:
            raise BlobStoreError(f"Could not delete {prefix}: {_code(e)}") from e
        return deleted

    async def _delete_batch(self, s3: Any, batch: list[dict[str, str]]) -> int:
        response = await s3.delete_objects(Bucket=self.bucket, Delete={"Objects": batch, "Quiet": True})
        errors = response.get("Errors") or []
        if errors:
            first = errors[0]
            raise BlobStoreError(
                f"Could not delete {len(errors)} file(s), e.g. {first.get('Key')}: {first.get('Code')}"
            )
        return len(batch)

    def native_location(self, key: str) -> tuple[str, str] | None:
        self._check(key)
        return (self.bucket, key)


def _code(e: ClientError) -> str:
    return str((e.response.get("Error") or {}).get("Code") or e)
