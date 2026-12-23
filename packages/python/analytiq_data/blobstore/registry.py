"""The ``blobs`` collection: one row per stored file (docs/blob_storage_backend_plan.md).

The store moves bytes; this collection records what is known of each file, as doc-router-delta's
``blobs`` table does::

    {
      _id: <store key>,                 # <env>/teams/<team_id>/docs/<doc_id>/...
      team_id, bucket, key,             # bucket and key as GridFS knew them (files, ocr, ...)
      content_type, size, sha256,       # sha256: hex, computed when written
      metadata: {...},                  # the dict GridFS kept with the file
      state: "pending" | "stored" | "deleting",
      pending: {...} | absent,          # a write not yet confirmed (below)
      created_at, updated_at,
    }

It is also the outbox that keeps MongoDB and the store in step, since one transaction cannot
cover both:

* **A write** first records what it is about to write in ``pending`` (a new file's row is created
  in state ``pending``), then writes to the store, then moves ``pending`` into the row's fields
  (state ``stored``). If the process dies in between, ``sweep`` finds the ``pending`` entry: when
  the store holds exactly those bytes, it completes the write; otherwise it drops the entry, and a
  row that was never stored goes with its file.
* **A delete** marks the rows ``deleting``, deletes the files, then the rows. A failed delete
  leaves rows ``deleting``, which ``sweep`` retries.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from .base import BlobNotFoundError, BlobStore, sha256_hex

logger = logging.getLogger(__name__)

COLLECTION = "blobs"
STATE_PENDING = "pending"
STATE_STORED = "stored"
STATE_DELETING = "deleting"
# A write or delete this old is taken as interrupted.
SWEEP_AFTER_SECS = 15 * 60


def _now() -> datetime:
    return datetime.now(UTC)


async def save_blob(
    db: Any,
    store: BlobStore,
    *,
    team_id: str,
    bucket: str,
    key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    metadata: dict[str, Any] | None = None,
    doc_id: str | None = None,
) -> dict[str, Any]:
    """Write a file and its row, replacing any file at the same ``(bucket, key)``; returns the row."""
    store_key = store.store_key(team_id, bucket, key, doc_id=doc_id)
    now = _now()
    pending = {
        "content_type": content_type or "application/octet-stream",
        "size": len(data),
        "sha256": sha256_hex(data),
        "metadata": dict(metadata or {}),
        "id": uuid.uuid4().hex,  # matched exactly (MongoDB keeps datetimes to the millisecond)
        "at": now,
    }
    # The intent first: a new file's row is created as pending; an existing row keeps its fields
    # (still describing what the store holds) until the write is confirmed.
    await db[COLLECTION].update_one(
        {"_id": store_key},
        {
            "$set": {"pending": pending, "updated_at": now},
            "$setOnInsert": {
                "team_id": team_id,
                "bucket": bucket,
                "key": key,
                "state": STATE_PENDING,
                "created_at": now,
            },
        },
        upsert=True,
    )
    await store.put(store_key, data, pending["content_type"])
    row = await db[COLLECTION].find_one_and_update(
        {"_id": store_key, "pending.id": pending["id"]},
        {"$set": _committed(pending), "$unset": {"pending": ""}},
        return_document=True,
    )
    return row or await db[COLLECTION].find_one({"_id": store_key}) or {}


def _committed(pending: dict[str, Any]) -> dict[str, Any]:
    return {
        "content_type": pending["content_type"],
        "size": pending["size"],
        "sha256": pending["sha256"],
        "metadata": pending.get("metadata") or {},
        "state": STATE_STORED,
        "updated_at": _now(),
    }


async def find_blob(db: Any, bucket: str, key: str) -> dict[str, Any] | None:
    """The stored row of a file known by its GridFS bucket and key, or None."""
    return await db[COLLECTION].find_one({"bucket": bucket, "key": key, "state": STATE_STORED})


async def load_blob(db: Any, store: BlobStore, bucket: str, key: str) -> dict[str, Any] | None:
    """A file as GridFS returned it (``{"blob", "metadata", "upload_date"}``, plus
    ``content_type`` and ``size``), or None when it has no stored row."""
    row = await find_blob(db, bucket, key)
    if row is None:
        return None
    try:
        data = await store.get(row["_id"])
    except BlobNotFoundError:
        logger.error(f"Blob store: {row['_id']} has a row but no file")
        return None
    return {
        "blob": data,
        "metadata": dict(row.get("metadata") or {}),
        "upload_date": row.get("updated_at") or row.get("created_at"),
        "content_type": row.get("content_type"),
        "size": row.get("size"),
    }


async def delete_blob(db: Any, store: BlobStore, bucket: str, key: str) -> bool:
    """Delete a file and its row; False when there was no row."""
    row = await db[COLLECTION].find_one_and_update(
        {"bucket": bucket, "key": key},
        {"$set": {"state": STATE_DELETING, "updated_at": _now()}},
    )
    if row is None:
        return False
    await store.delete(row["_id"])
    await db[COLLECTION].delete_one({"_id": row["_id"], "state": STATE_DELETING})
    return True


async def delete_blob_prefix(db: Any, store: BlobStore, prefix: str) -> int:
    """Delete every file under a store prefix (a team, a document, a flow run) and their rows;
    returns how many rows."""
    store._check_prefix(prefix)
    match = {"_id": {"$regex": f"^{re.escape(prefix)}"}}
    result = await db[COLLECTION].update_many(match, {"$set": {"state": STATE_DELETING, "updated_at": _now()}})
    await store.delete_prefix(prefix)
    await db[COLLECTION].delete_many({**match, "state": STATE_DELETING})
    return result.matched_count


async def sweep(db: Any, store: BlobStore, *, older_than_secs: float = SWEEP_AFTER_SECS) -> dict[str, int]:
    """Finish or undo writes and deletes that were interrupted (rows of this store's environment).

    Returns counts: ``completed`` (writes whose bytes reached the store), ``dropped`` (writes
    that did not; a never-stored row is deleted with its file), ``deleted`` (deletes retried)."""
    cutoff = _now() - timedelta(seconds=older_than_secs)
    mine = {"_id": {"$regex": f"^{re.escape(store.prefix)}"}}
    counts = {"completed": 0, "dropped": 0, "deleted": 0}

    async for row in db[COLLECTION].find({**mine, "pending.at": {"$lt": cutoff}}):
        pending = row["pending"]
        try:
            matches = await store.sha256(row["_id"]) == pending["sha256"]
        except BlobNotFoundError:
            matches = False
        if matches:
            done = await db[COLLECTION].update_one(
                {"_id": row["_id"], "pending.id": pending["id"]},
                {"$set": _committed(pending), "$unset": {"pending": ""}},
            )
            counts["completed"] += done.modified_count
            continue
        if row.get("state") == STATE_PENDING:  # never stored: nothing refers to it yet
            await store.delete(row["_id"])
            gone = await db[COLLECTION].delete_one({"_id": row["_id"], "pending.id": pending["id"]})
            counts["dropped"] += gone.deleted_count
        else:  # the stored version stands
            done = await db[COLLECTION].update_one(
                {"_id": row["_id"], "pending.id": pending["id"]}, {"$unset": {"pending": ""}}
            )
            counts["dropped"] += done.modified_count

    async for row in db[COLLECTION].find({**mine, "state": STATE_DELETING, "updated_at": {"$lt": cutoff}}):
        await store.delete(row["_id"])
        gone = await db[COLLECTION].delete_one({"_id": row["_id"], "state": STATE_DELETING})
        counts["deleted"] += gone.deleted_count

    if any(counts.values()):
        logger.info(f"Blob store sweep: {counts}")
    return counts
