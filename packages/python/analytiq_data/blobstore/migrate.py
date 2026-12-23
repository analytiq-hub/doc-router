"""Moving files between GridFS and the stores (docs/blob_storage_backend_plan.md, phase 4).

``uv run blobstore`` (``cli.py``) calls these:

* ``migrate_from_gridfs``: copy each GridFS file to the store with its ``blobs`` row (the file's
  team found from the document, execution or flow that owns it), check its SHA-256 in the store,
  and leave GridFS as it is.
* ``migrate_between_stores``: copy every file with a ``blobs`` row from one store to the same key
  in another (local disk to S3, S3 to a local disk, bucket to bucket), checking each against its
  row; the rows do not change.
* ``purge_gridfs`` and ``purge_store``: delete from a source what is verified in the store in use.
* ``gridfs_status`` and ``store_status``: what is left.

Each can be stopped and run again: what is copied and verified is skipped.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from motor.motor_asyncio import AsyncIOMotorGridFSBucket

from . import registry
from .base import GRIDFS_BUCKETS, BlobNotFoundError, BlobStore, BlobStoreError, sha256_hex
from .files import resolve_owner

logger = logging.getLogger(__name__)

STATE_COLLECTION = "blobstore_state"
# A file in the store in use without a row is an orphan only once it is this old: a setup check
# writes and deletes its test file within seconds.
ORPHAN_MIN_AGE_SECS = 3600
GRIDFS_STATE_ID = "gridfs"
_LISTED = 20  # orphans and failures named in a report; the rest are counted


@dataclass
class Report:
    """What a command did, or would do with ``dry_run``."""

    copied: int = 0
    copied_bytes: int = 0
    skipped: int = 0  # already copied and verified (or, from GridFS, a newer copy is in the store)
    deleted: int = 0
    deleted_bytes: int = 0
    left: int = 0  # not deleted: not verified in the store in use
    orphans: list[str] = field(default_factory=list)
    orphan_count: int = 0
    failures: list[str] = field(default_factory=list)
    failure_count: int = 0
    dropped_collections: list[str] = field(default_factory=list)

    def orphan(self, name: str) -> None:
        self.orphan_count += 1
        if len(self.orphans) < _LISTED:
            self.orphans.append(name)

    def fail(self, name: str, why: str) -> None:
        self.failure_count += 1
        if len(self.failures) < _LISTED:
            self.failures.append(f"{name}: {why}")

    @property
    def ok(self) -> bool:
        return self.failure_count == 0


Say = Callable[[str], None]


def _quiet(_message: str) -> None:
    return None


async def _gather_limited(items: AsyncIterator[Any], work: Callable[[Any], Awaitable[None]], concurrency: int) -> None:
    """Run ``work`` on every item, at most ``concurrency`` at once, without loading them all."""
    pending: set[asyncio.Task] = set()
    async for item in items:
        pending.add(asyncio.create_task(work(item)))
        if len(pending) >= max(1, concurrency):
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
    if pending:
        for task in await asyncio.gather(*pending, return_exceptions=True):
            if isinstance(task, BaseException):
                raise task


# -- GridFS ---------------------------------------------------------------------------------


async def _gridfs_files(db: Any, bucket: str) -> AsyncIterator[dict[str, Any]]:
    """Each key's newest GridFS file (``save_blob_async`` replaced files, but an interrupted save
    can leave two)."""
    seen: set[str] = set()
    async for f in db[f"{bucket}.files"].find({}, {"filename": 1, "length": 1, "uploadDate": 1, "metadata": 1}).sort(
        [("uploadDate", -1), ("_id", -1)]
    ):
        name = f.get("filename")
        if not name or name in seen:
            continue
        seen.add(name)
        yield f


async def _read_gridfs(db: Any, bucket: str, file_id: Any) -> bytes:
    stream = await AsyncIOMotorGridFSBucket(db, bucket_name=bucket).open_download_stream(file_id)
    return await stream.read()


def _as_utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def migrate_from_gridfs(
    db: Any,
    target: BlobStore,
    *,
    buckets: tuple[str, ...] = GRIDFS_BUCKETS,
    dry_run: bool = False,
    concurrency: int = 4,
    say: Say = _quiet,
) -> Report:
    """Copy GridFS files to ``target`` with their ``blobs`` rows; GridFS is not touched."""
    report = Report()

    for bucket in buckets:
        say(f"{bucket}: copying to {target.describe()}")
        before = (report.copied, report.skipped, report.orphan_count, report.failure_count)

        async def one(f: dict[str, Any], bucket: str = bucket) -> None:
            key = f["filename"]
            if await registry.find_blob(db, bucket, key) is not None:
                report.skipped += 1  # copied before, or written by the app since (newer)
                return
            owner = await resolve_owner(db, bucket, key)
            if owner is None:
                report.orphan(f"{bucket}/{key}")
                return
            team_id, doc_id = owner
            if dry_run:
                report.copied += 1
                report.copied_bytes += int(f.get("length") or 0)
                return
            for attempt in range(2):
                try:
                    data = await _read_gridfs(db, bucket, f["_id"])
                    metadata = dict(f.get("metadata") or {})
                    row = await registry.save_blob(
                        db, target, team_id=team_id, bucket=bucket, key=key, data=data,
                        content_type=str(metadata.get("type") or metadata.get("mime_type") or "application/octet-stream"),
                        metadata=metadata, doc_id=doc_id,
                    )
                    if await target.sha256(row["_id"]) != sha256_hex(data):
                        raise BlobStoreError("the copy in the store differs")
                    # Keep the GridFS file's date: it is what was shown (an OCR result's date).
                    uploaded = _as_utc(f.get("uploadDate"))
                    if uploaded:
                        await db[registry.COLLECTION].update_one(
                            {"_id": row["_id"]}, {"$set": {"created_at": uploaded, "updated_at": uploaded}}
                        )
                    report.copied += 1
                    report.copied_bytes += len(data)
                    return
                except Exception as e:
                    if attempt == 0:
                        continue
                    # Not recorded: the next run tries again.
                    await registry.delete_blob(db, target, bucket, key)
                    report.fail(f"{bucket}/{key}", str(e))

        await _gather_limited(_gridfs_files(db, bucket), one, concurrency)
        copied, skipped, orphans, failed = (
            now - then for now, then in zip(
                (report.copied, report.skipped, report.orphan_count, report.failure_count), before
            )
        )
        say(f"{bucket}: {copied} copied, {skipped} already in the store, {orphans} orphans, {failed} failed")
    return report


async def purge_gridfs(
    db: Any,
    store: BlobStore,
    *,
    buckets: tuple[str, ...] = GRIDFS_BUCKETS,
    orphans: bool = False,
    dry_run: bool = False,
    say: Say = _quiet,
) -> Report:
    """Delete the GridFS files whose copy in ``store`` (the store in use) matches its row; with
    ``orphans``, also the files nothing owns. When all four buckets are empty, drop their
    collections and record that GridFS is gone (the app then stops reading it)."""
    report = Report()
    for bucket in buckets:
        fs = AsyncIOMotorGridFSBucket(db, bucket_name=bucket)
        before = (report.deleted, report.left)
        async for f in db[f"{bucket}.files"].find({}, {"filename": 1, "length": 1}):
            key = f.get("filename") or ""
            row = await registry.find_blob(db, bucket, key)
            verified = False
            if row is not None:
                try:
                    verified = await store.sha256(row["_id"]) == row.get("sha256")
                except BlobNotFoundError:
                    verified = False
            elif orphans and await resolve_owner(db, bucket, key) is None:
                verified = True  # an orphan, deleted as asked
            if not verified:
                report.left += 1
                if row is None and await resolve_owner(db, bucket, key) is None:
                    report.orphan(f"{bucket}/{key}")
                else:
                    report.fail(f"{bucket}/{key}", "not copied, or its copy in the store differs")
                continue
            report.deleted += 1
            report.deleted_bytes += int(f.get("length") or 0)
            if not dry_run:
                await fs.delete(f["_id"])
        say(f"{bucket}: {report.deleted - before[0]} deleted, {report.left - before[1]} left")

    if not dry_run and all([await db[f"{b}.files"].count_documents({}, limit=1) == 0 for b in GRIDFS_BUCKETS]):
        names = set(await db.list_collection_names())
        for b in GRIDFS_BUCKETS:
            for suffix in ("files", "chunks"):
                name = f"{b}.{suffix}"
                if name in names:
                    await db.drop_collection(name)
                    report.dropped_collections.append(name)
        await db[STATE_COLLECTION].update_one(
            {"_id": GRIDFS_STATE_ID}, {"$set": {"purged_at": datetime.now(UTC)}}, upsert=True
        )
        say("GridFS is empty: its collections are dropped, and the app no longer reads it")
    return report


async def gridfs_status(db: Any) -> dict[str, Any]:
    """Per bucket: files in GridFS, copied (a stored row), orphans, left; and whether GridFS is gone."""
    out: dict[str, Any] = {"purged_at": None, "buckets": {}}
    state = await db[STATE_COLLECTION].find_one({"_id": GRIDFS_STATE_ID})
    if state:
        out["purged_at"] = state.get("purged_at")
    for bucket in GRIDFS_BUCKETS:
        counts = {"files": 0, "copied": 0, "orphans": 0, "left": 0}
        async for f in _gridfs_files(db, bucket):
            counts["files"] += 1
            if await registry.find_blob(db, bucket, f["filename"]) is not None:
                counts["copied"] += 1
            elif await resolve_owner(db, bucket, f["filename"]) is None:
                counts["orphans"] += 1
            else:
                counts["left"] += 1
        out["buckets"][bucket] = counts
    return out


# -- between stores -------------------------------------------------------------------------


def _check_pair(source: BlobStore, target: BlobStore) -> None:
    if source.describe() == target.describe():
        raise BlobStoreError(f"The source and the target are the same store: {source.describe()}")
    if source.prefix != target.prefix:
        raise BlobStoreError(
            f"The stores are for different environments ({source.prefix} and {target.prefix}): "
            "files keep their keys, so both must be for the same ENV"
        )


async def _rows(db: Any, prefix: str) -> AsyncIterator[dict[str, Any]]:
    import re

    async for row in db[registry.COLLECTION].find(
        {"_id": {"$regex": f"^{re.escape(prefix)}"}, "state": registry.STATE_STORED},
        {"_id": 1, "sha256": 1, "content_type": 1, "size": 1},
    ):
        yield row


async def migrate_between_stores(
    db: Any,
    source: BlobStore,
    target: BlobStore,
    *,
    dry_run: bool = False,
    concurrency: int = 4,
    say: Say = _quiet,
) -> Report:
    """Copy every file with a ``blobs`` row from ``source`` to the same key in ``target``,
    checking each against its row's SHA-256. The rows do not change; files in the source without
    a row are listed as orphans and not copied."""
    _check_pair(source, target)
    report = Report()
    say(f"copying {source.describe()} to {target.describe()}")
    known: set[str] = set()

    async def one(row: dict[str, Any]) -> None:
        key, want = row["_id"], row.get("sha256")
        known.add(key)
        try:
            if await target.stat(key) is not None and await target.sha256(key) == want:
                report.skipped += 1
                return
        except BlobNotFoundError:
            pass
        if dry_run:
            report.copied += 1
            report.copied_bytes += int(row.get("size") or 0)
            return
        for attempt in range(2):
            try:
                data = await source.get(key)
                if sha256_hex(data) != want:
                    raise BlobStoreError("the source's file differs from its row")
                await target.put(key, data, row.get("content_type") or "application/octet-stream")
                if await target.sha256(key) != want:
                    raise BlobStoreError("the copy differs")
                report.copied += 1
                report.copied_bytes += len(data)
                return
            except BlobNotFoundError:
                report.fail(key, "missing in the source")
                return
            except Exception as e:
                if attempt == 0:
                    continue
                report.fail(key, str(e))

    await _gather_limited(_rows(db, source.prefix), one, concurrency)
    async for key in source.iter_keys(source.prefix):
        if key not in known:
            report.orphan(key)
    say(f"{report.copied} copied, {report.skipped} already in the target, "
        f"{report.orphan_count} orphans, {report.failure_count} failed")
    return report


async def purge_store(
    db: Any,
    source: BlobStore,
    store: BlobStore,
    *,
    orphans: bool = False,
    dry_run: bool = False,
    say: Say = _quiet,
) -> Report:
    """Delete from ``source`` (an old store) the files whose copy in ``store`` (the store in use)
    matches its row; with ``orphans``, also its files without a row.

    ``source`` may be the store in use only with ``orphans``: then only its files without any
    ``blobs`` row (in whatever state), older than an hour, are deleted, never a file a row refers
    to. A write records its row before it uploads, so a file without one is never being written."""
    in_use = source.describe() == store.describe()
    if in_use:
        if not orphans:
            raise BlobStoreError(
                f"{source.describe()} is the store in use: only its orphans can be purged (--orphans)"
            )
        if source.prefix != store.prefix:
            raise BlobStoreError("The stores are for different environments")
        return await _purge_orphans_in_use(db, source, dry_run=dry_run, say=say)
    _check_pair(source, store)
    report = Report()
    async for key in source.iter_keys(source.prefix):
        row = await db[registry.COLLECTION].find_one({"_id": key, "state": registry.STATE_STORED}, {"sha256": 1})
        if row is None:
            if not orphans:
                report.left += 1
                report.orphan(key)
                continue
        else:
            try:
                ok = await store.sha256(key) == row.get("sha256")
            except BlobNotFoundError:
                ok = False
            if not ok:
                report.left += 1
                report.fail(key, "not in the store in use, or its copy differs")
                continue
        info = await source.stat(key)
        report.deleted += 1
        report.deleted_bytes += info.size if info else 0
        if not dry_run:
            await source.delete(key)
    say(f"{report.deleted} deleted from {source.describe()}, {report.left} left")
    return report


async def _purge_orphans_in_use(db: Any, store: BlobStore, *, dry_run: bool, say: Say) -> Report:
    report = Report()
    cutoff = datetime.now(UTC).timestamp() - ORPHAN_MIN_AGE_SECS
    async for key in store.iter_keys(store.prefix):
        if await db[registry.COLLECTION].find_one({"_id": key}, {"_id": 1}) is not None:
            continue  # a row refers to it (stored, or being written or deleted): never touched
        info = await store.stat(key)
        if info is None:
            continue
        modified = _as_utc(info.last_modified)
        if modified is not None and modified.timestamp() > cutoff:
            report.left += 1  # too recent to be sure nothing is writing it
            continue
        report.orphan(key)
        report.deleted += 1
        report.deleted_bytes += info.size
        if not dry_run:
            await store.delete(key)
    say(f"{report.deleted} orphan(s) deleted from {store.describe()}, {report.left} too recent to delete")
    return report


async def store_status(db: Any, source: BlobStore, store: BlobStore | None) -> dict[str, Any]:
    """Files in ``source``: with a row, of which in ``store`` (the store in use), and orphans."""
    counts = {"files": 0, "with_row": 0, "in_store": 0, "orphans": 0}
    async for key in source.iter_keys(source.prefix):
        counts["files"] += 1
        row = await db[registry.COLLECTION].find_one({"_id": key, "state": registry.STATE_STORED}, {"sha256": 1})
        if row is None:
            counts["orphans"] += 1
            continue
        counts["with_row"] += 1
        if store is not None and store.describe() != source.describe():
            try:
                if await store.sha256(key) == row.get("sha256"):
                    counts["in_store"] += 1
            except BlobNotFoundError:
                pass
    return counts
