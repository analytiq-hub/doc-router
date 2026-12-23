"""What the app calls to keep files: the configured store and its ``blobs`` rows, with GridFS read
as a fallback for files not yet moved (docs/blob_storage_backend_plan.md, phase 2).

Files are still named by their GridFS bucket and key (``files``/``<doc_id>.pdf``,
``ocr``/``<doc_id>_text``, ``flow_blobs``/``<execution_id>/...``, ``flow_pins``/``pin/<rev>/...``):

* ``write_blob`` writes to the store, with a ``blobs`` row. It needs the file's team (and, for a
  document's file, the document): the caller passes them when it has them, else they are found
  from the key (``resolve_owner``).
* ``read_blob`` reads the row's file; a file with no row is read from GridFS, where files written
  before the upgrade stay until ``uv run blobstore migrate`` copies them.
* ``remove_blob`` and ``remove_blobs_by_prefix`` delete the store's file and row, and any GridFS
  copy.
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId

from .base import GRIDFS_BUCKETS, BlobStore, BlobStoreError, ocr_doc_id
from .factory import configured_backend, make_local_store, make_s3_store
from . import registry

logger = logging.getLogger(__name__)

_stores: dict[tuple, BlobStore] = {}
# Whether `uv run blobstore purge --from gridfs` emptied GridFS, per database: the app then stops
# reading it. Checked at most once a minute.
_GRIDFS_RECHECK_SECS = 60.0
_gridfs_retired: dict[str, tuple[bool, float]] = {}


async def gridfs_retired(db: Any) -> bool:
    """True once GridFS has been purged (``blobstore_state`` ``gridfs.purged_at``)."""
    name = getattr(db, "name", "")
    cached = _gridfs_retired.get(name)
    now = time.monotonic()
    if cached is not None and (cached[0] or now - cached[1] < _GRIDFS_RECHECK_SECS):
        return cached[0]
    state = await db["blobstore_state"].find_one({"_id": "gridfs"}, {"purged_at": 1})
    retired = bool(state and state.get("purged_at"))
    _gridfs_retired[name] = (retired, now)
    return retired


def _config_key() -> tuple:
    return (
        configured_backend(),
        os.environ.get("ENV", "dev"),
        os.environ.get("AWS_S3_BUCKET_NAME", ""),
        os.environ.get("LOCAL_BLOB_ROOT", ""),
        os.environ.get("S3_ENDPOINT_URL", ""),
        os.environ.get("AWS_S3_SSE", ""),
        os.environ.get("AWS_S3_SSE_KMS_KEY_ID", ""),
    )


def get_store(analytiq_client: Any) -> BlobStore:
    """The install's store (one per configuration); ``BlobStoreError`` when none is configured."""
    key = _config_key()
    store = _stores.get(key)
    if store is None:
        backend = key[0]
        if backend == "local":
            store = make_local_store()
        elif backend == "s3":
            store = make_s3_store(analytiq_client)
        else:
            raise BlobStoreError(
                "No blob store is configured: set AWS_S3_BUCKET_NAME, or BLOB_BACKEND=local and "
                "LOCAL_BLOB_ROOT (docs/blob_storage_backend_plan.md)"
            )
        _stores[key] = store
    return store


def require_store() -> str:
    """Check at startup that a store is configured; returns its description."""
    backend = configured_backend()
    if backend is None:
        raise BlobStoreError(
            "No blob store is configured: set AWS_S3_BUCKET_NAME, or BLOB_BACKEND=local and "
            "LOCAL_BLOB_ROOT (docs/blob_storage_backend_plan.md)"
        )
    from .factory import describe_configured_store

    description = describe_configured_store()
    if description.startswith("misconfigured"):
        raise BlobStoreError(f"The blob store is {description}")
    return description


async def check_store_at_startup(analytiq_client: Any) -> None:
    """A local disk is checked at startup (write, read, delete a test file), so a root the app
    cannot use stops it with the reason instead of failing the first upload. S3 is checked by the
    setup check in System > AWS, not at every start."""
    if configured_backend() != "local":
        return
    from .check import check_store

    ok, detail = await check_store(get_store(analytiq_client))
    if not ok:
        raise BlobStoreError(f"The local blob store cannot be used: {detail}")
    logger.info(f"Blob store: {detail}")


def _db(analytiq_client: Any):
    return analytiq_client.mongodb_async[analytiq_client.env]


def _oid(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


async def resolve_owner(db: Any, bucket: str, key: str) -> tuple[str, str | None] | None:
    """``(team_id, doc_id)`` of a file known by its GridFS bucket and key, from the row that owns
    it: the document (``files``, ``ocr``), the flow execution (``flow_blobs``) or the flow of the
    revision (``flow_pins``). ``doc_id`` is set for document files only. None when no row owns it
    (an orphan)."""
    if bucket == "files":
        doc = await db.docs.find_one(
            {"$or": [{"mongo_file_name": key}, {"pdf_file_name": key}]}, {"team_id": 1}
        )
        return (str(doc["team_id"]), str(doc["_id"])) if doc and doc.get("team_id") else None
    if bucket == "ocr":
        oid = _oid(ocr_doc_id(key) or "")
        doc = await db.docs.find_one({"_id": oid}, {"team_id": 1}) if oid else None
        return (str(doc["team_id"]), str(doc["_id"])) if doc and doc.get("team_id") else None
    if bucket == "flow_blobs":
        oid = _oid(key.split("/", 1)[0])
        row = await db.flow_executions.find_one({"_id": oid}, {"team_id": 1}) if oid else None
        return (str(row["team_id"]), None) if row and row.get("team_id") else None
    if bucket == "flow_pins":
        parts = key.split("/")
        oid = _oid(parts[1]) if len(parts) > 2 and parts[0] == "pin" else None
        rev = await db.flow_revisions.find_one({"_id": oid}, {"flow_id": 1}) if oid else None
        flow_oid = _oid(str(rev.get("flow_id"))) if rev else None
        flow = await db.flows.find_one({"_id": flow_oid}, {"team_id": 1}) if flow_oid else None
        return (str(flow["team_id"]), None) if flow and flow.get("team_id") else None
    raise BlobStoreError(f"Unknown blob bucket: {bucket!r}")


def _content_type(metadata: dict[str, Any] | None) -> str:
    meta = metadata or {}
    return str(meta.get("type") or meta.get("mime_type") or "application/octet-stream")


async def write_blob(
    analytiq_client: Any,
    bucket: str,
    key: str,
    blob: bytes,
    metadata: dict[str, Any] | None = None,
    *,
    team_id: str | None = None,
    doc_id: str | None = None,
) -> dict[str, Any]:
    """Write a file to the store with its ``blobs`` row (replacing any file at the same key)."""
    if bucket not in GRIDFS_BUCKETS:
        raise BlobStoreError(f"Unknown blob bucket: {bucket!r}")
    db = _db(analytiq_client)
    if team_id is None or (bucket == "files" and doc_id is None):
        owner = await resolve_owner(db, bucket, key)
        if owner is None:
            raise BlobStoreError(f"No document, execution or flow owns {bucket}/{key}: pass its team")
        team_id = team_id or owner[0]
        doc_id = doc_id or owner[1]
    return await registry.save_blob(
        db,
        get_store(analytiq_client),
        team_id=str(team_id),
        bucket=bucket,
        key=key,
        data=blob,
        content_type=_content_type(metadata),
        metadata=metadata,
        doc_id=doc_id,
    )


async def read_blob(analytiq_client: Any, bucket: str, key: str) -> dict[str, Any] | None:
    """``{"blob", "metadata", "upload_date", ...}``, from the store, else GridFS; None if neither."""
    db = _db(analytiq_client)
    if await registry.find_blob(db, bucket, key) is not None:
        found = await registry.load_blob(db, get_store(analytiq_client), bucket, key)
        if found is not None:
            return found
    import analytiq_data as ad

    if await gridfs_retired(db):
        return None
    return await ad.mongodb.blob.get_blob_async(analytiq_client, bucket=bucket, key=key)


async def remove_blob(analytiq_client: Any, bucket: str, key: str) -> None:
    """Delete a file: the store's copy and row, and any GridFS copy."""
    db = _db(analytiq_client)
    if await db[registry.COLLECTION].find_one({"bucket": bucket, "key": key}, {"_id": 1}):
        await registry.delete_blob(db, get_store(analytiq_client), bucket, key)
    await _remove_gridfs(analytiq_client, bucket, key)


async def remove_blobs_by_prefix(analytiq_client: Any, bucket: str, prefix: str) -> int:
    """Delete every file whose key starts with ``prefix`` (``<execution_id>/``,
    ``pin/<rev>/``): the store's copies and rows, and any GridFS copies. Returns how many."""
    db = _db(analytiq_client)
    match = {"bucket": bucket, "key": {"$regex": f"^{re.escape(prefix)}"}}
    deleted = 0
    keys = [row["key"] async for row in db[registry.COLLECTION].find(match, {"key": 1})]
    if keys:
        store = get_store(analytiq_client)
        for key in keys:
            if await registry.delete_blob(db, store, bucket, key):
                deleted += 1
    import analytiq_data as ad

    if not await gridfs_retired(db):
        deleted += await ad.mongodb.blob.delete_blobs_by_prefix_async(analytiq_client, bucket=bucket, prefix=prefix)
    return deleted


async def native_location(analytiq_client: Any, bucket: str, key: str) -> tuple[str, str] | None:
    """``(bucket, key)`` where an AWS service (Textract) can read a stored file itself: a file in
    the S3 store. None for a file on a local disk, one not yet moved out of GridFS, or one that is
    not there: the caller then hands the bytes over instead."""
    row = await registry.find_blob(_db(analytiq_client), bucket, key)
    if row is None:
        return None
    try:
        return get_store(analytiq_client).native_location(row["_id"])
    except BlobStoreError:
        return None


async def find_metadata(analytiq_client: Any, bucket: str, keys: list[str]) -> dict[str, dict[str, Any]]:
    """The metadata of the files that exist among ``keys``: from their ``blobs`` rows, else from
    GridFS for files not yet moved. A key that is in neither is left out."""
    if not keys:
        return {}
    db = _db(analytiq_client)
    found: dict[str, dict[str, Any]] = {}
    async for row in db[registry.COLLECTION].find(
        {"bucket": bucket, "key": {"$in": keys}, "state": registry.STATE_STORED}, {"key": 1, "metadata": 1}
    ):
        found[str(row["key"])] = dict(row.get("metadata") or {})
    rest = [] if await gridfs_retired(db) else [k for k in keys if k not in found]
    if rest:
        async for row in db[f"{bucket}.files"].find({"filename": {"$in": rest}}, {"filename": 1, "metadata": 1}):
            found.setdefault(str(row["filename"]), dict(row.get("metadata") or {}))
    return found


async def _remove_gridfs(analytiq_client: Any, bucket: str, key: str) -> None:
    import analytiq_data as ad

    db = _db(analytiq_client)
    if await gridfs_retired(db) or await db[f"{bucket}.files"].find_one({"filename": key}, {"_id": 1}) is None:
        return
    await ad.mongodb.blob.delete_blob_async(analytiq_client, bucket=bucket, key=key)
