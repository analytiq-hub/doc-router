"""``uv run blobstore``: move an install's files out of GridFS, or from one store to another
(docs/blob_storage_backend_plan.md, phase 4).

    migrate --from gridfs|local|s3 --to local|s3   copy, check, never delete
    status  [--from gridfs|local|s3]                what is copied and what is left
    purge   --from gridfs|local|s3                  delete from the source what the store in use holds

Settings come from the process environment (``uv run blobstore`` loads the repository's ``.env``
first): ``MONGODB_URI``, ``ENV``, ``BLOB_BACKEND``, ``AWS_S3_BUCKET_NAME``, ``LOCAL_BLOB_ROOT``.
A local disk's folder is ``--from-root`` / ``--to-root`` (default ``LOCAL_BLOB_ROOT``), a bucket
``--from-bucket`` / ``--to-bucket`` (default ``AWS_S3_BUCKET_NAME``).

In a container without the repository (Compose, the Marketplace AMI, Kubernetes) the same commands
run as ``python -m analytiq_data.blobstore.cli <command> ...`` in the backend image.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

PREFIX = "[blobstore]"


def _say(message: str) -> None:
    print(f"{PREFIX} {message}", flush=True)


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="blobstore",
        description="Move document files, OCR output and flow files out of GridFS, or between stores.",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def ends(sp: argparse.ArgumentParser, *, to: bool) -> None:
        sp.add_argument("--from-root", help="the source's local folder (default LOCAL_BLOB_ROOT)")
        sp.add_argument("--from-bucket", help="the source's bucket (default AWS_S3_BUCKET_NAME)")
        if to:
            sp.add_argument("--to-root", help="the target's local folder (default LOCAL_BLOB_ROOT)")
            sp.add_argument("--to-bucket", help="the target's bucket (default AWS_S3_BUCKET_NAME)")

    m = sub.add_parser("migrate", help="copy files to a store, checking each; never deletes")
    m.add_argument("--from", dest="source", required=True, choices=["gridfs", "local", "s3"])
    m.add_argument("--to", dest="target", required=True, choices=["local", "s3"])
    ends(m, to=True)
    m.add_argument("--bucket", action="append", choices=["files", "ocr", "flow_blobs", "flow_pins"],
                   help="GridFS bucket(s) to copy (default all four); with --from gridfs")
    m.add_argument("--concurrency", type=int, default=4, help="files copied at once (default 4)")
    m.add_argument("--dry-run", action="store_true", help="say what would be copied; change nothing")

    s = sub.add_parser("status", help="what is copied and what is left")
    s.add_argument("--from", dest="source", default="gridfs", choices=["gridfs", "local", "s3"])
    ends(s, to=False)

    d = sub.add_parser(
        "purge",
        help="delete from the source what the store in use holds and matches (asks first, unless --yes); "
             "with --orphans on the store in use, only its files nothing refers to",
    )
    d.add_argument("--from", dest="source", required=True, choices=["gridfs", "local", "s3"])
    ends(d, to=False)
    d.add_argument("--bucket", action="append", choices=["files", "ocr", "flow_blobs", "flow_pins"],
                   help="GridFS bucket(s) to purge (default all four); with --from gridfs")
    d.add_argument("--orphans", action="store_true", help="also delete files nothing refers to")
    d.add_argument("--dry-run", action="store_true", help="say what would be deleted; change nothing")
    d.add_argument("--yes", action="store_true", help="do not ask before deleting (for scripts)")
    return p


def _store(kind: str, root: str | None, bucket: str | None, aq: Any):
    from .factory import make_local_store, make_s3_store

    env_name = os.environ.get("ENV", "dev")
    if kind == "local":
        return make_local_store(root or os.environ.get("LOCAL_BLOB_ROOT", ""), env_name=env_name)
    return make_s3_store(aq, bucket=bucket or os.environ.get("AWS_S3_BUCKET_NAME", ""), env_name=env_name)


def _report(report, *, verb: str, dry_run: bool = False) -> None:
    if verb == "copied":
        _say(f"{'would copy' if dry_run else 'copied'} {report.copied} file(s), {_size(report.copied_bytes)}; "
             f"{report.skipped} already there")
    else:
        _say(f"{'would delete' if dry_run else 'deleted'} {report.deleted} file(s), "
             f"{_size(report.deleted_bytes)}; {report.left} left")
    if report.orphan_count:
        _say(f"{report.orphan_count} orphan(s), files nothing refers to"
             f"{' (not copied)' if verb == 'copied' else ''}:")
        for name in report.orphans:
            print(f"    {name}")
        if report.orphan_count > len(report.orphans):
            print(f"    ... and {report.orphan_count - len(report.orphans)} more")
    if report.failure_count:
        _say(f"{report.failure_count} failed:")
        for line in report.failures:
            print(f"    {line}")
        if report.failure_count > len(report.failures):
            print(f"    ... and {report.failure_count - len(report.failures)} more")
    if report.dropped_collections:
        _say(f"dropped {', '.join(report.dropped_collections)}")


def _confirm(question: str) -> bool:
    try:
        return input(f"{PREFIX} {question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


async def _run(args: argparse.Namespace) -> int:
    import analytiq_data as ad
    from . import migrate as mig
    from .base import GRIDFS_BUCKETS, BlobStoreError
    from .files import get_store

    env_name = os.environ.get("ENV", "dev")
    aq = ad.common.get_analytiq_client(env=env_name, name="blobstore")
    db = aq.mongodb_async[env_name]
    _say(f"database '{env_name}'")
    try:
        configured = get_store(aq)
    except BlobStoreError:
        configured = None

    try:
        if args.command == "migrate":
            target = _store(args.target, args.to_root, args.to_bucket, aq)
            if args.source == "gridfs":
                if configured is not None and configured.describe() != target.describe():
                    _say(f"note: the app is configured with {configured.describe()}, not {target.describe()}: "
                         "it writes new files there")
                report = await mig.migrate_from_gridfs(
                    db, target, buckets=tuple(args.bucket or GRIDFS_BUCKETS), dry_run=args.dry_run,
                    concurrency=args.concurrency, say=_say,
                )
            else:
                source = _store(args.source, args.from_root, args.from_bucket, aq)
                report = await mig.migrate_between_stores(
                    db, source, target, dry_run=args.dry_run, concurrency=args.concurrency, say=_say
                )
            if args.dry_run:
                _say("dry run: nothing was copied")
            _report(report, verb="copied", dry_run=args.dry_run)
            return 0 if report.ok else 1

        if args.command == "status":
            if args.source == "gridfs":
                st = await mig.gridfs_status(db)
                if st["purged_at"]:
                    _say(f"GridFS was purged on {st['purged_at']:%Y-%m-%d %H:%M} UTC; the app no longer reads it")
                for bucket, c in st["buckets"].items():
                    _say(f"{bucket:11} {c['files']:7} in GridFS: {c['copied']} copied, "
                         f"{c['left']} left, {c['orphans']} orphans")
                if configured is not None:
                    _say(f"the store in use: {configured.describe()}")
            else:
                source = _store(args.source, args.from_root, None if args.source == "local" else args.from_bucket, aq)
                c = await mig.store_status(db, source, configured)
                _say(f"{source.describe()}: {c['files']} file(s), {c['with_row']} with a row "
                     f"({c['in_store']} verified in the store in use), {c['orphans']} orphans")
            return 0

        if args.command == "purge":
            if configured is None:
                _say("no store is configured (BLOB_BACKEND, AWS_S3_BUCKET_NAME, LOCAL_BLOB_ROOT): nothing to check against")
                return 1
            if args.source == "gridfs":
                plan = await mig.purge_gridfs(db, configured, buckets=tuple(args.bucket or GRIDFS_BUCKETS),
                                              orphans=args.orphans, dry_run=True)
                where = "GridFS"
            else:
                source = _store(args.source, args.from_root, args.from_bucket, aq)
                plan = await mig.purge_store(db, source, configured, orphans=args.orphans, dry_run=True)
                where = source.describe()
            if args.source != "gridfs" and source.describe() == configured.describe():
                _say(f"{where} is the store in use: {plan.deleted} orphan(s), {_size(plan.deleted_bytes)}, "
                     f"files no row refers to, can be deleted; {plan.left} too recent to delete")
            else:
                _say(f"{where}: {plan.deleted} file(s), {_size(plan.deleted_bytes)}, are verified in "
                     f"{configured.describe()} and can be deleted; {plan.left} would be left")
            if args.dry_run or plan.deleted == 0:
                if args.dry_run:
                    _say("dry run: nothing was deleted")
                _report(plan, verb="deleted", dry_run=True)
                return 0 if plan.ok else 1
            # Asked y/N unless --yes; with no terminal to answer, it cancels.
            if not args.yes and not _confirm(f"Delete {plan.deleted} file(s) from {where}?"):
                _say("cancelled: nothing was deleted")
                return 1
            if args.source == "gridfs":
                report = await mig.purge_gridfs(db, configured, buckets=tuple(args.bucket or GRIDFS_BUCKETS),
                                                orphans=args.orphans, say=_say)
            else:
                report = await mig.purge_store(db, source, configured, orphans=args.orphans, say=_say)
            _report(report, verb="deleted")
            return 0 if report.ok else 1
    except BlobStoreError as e:
        _say(str(e))
        return 1
    return 2


async def _run_and_close(args: argparse.Namespace) -> int:
    from .factory import close_clients

    try:
        return await _run(args)
    finally:
        await close_clients()  # before the loop ends: no unclosed-session noise at exit


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    return asyncio.run(_run_and_close(args))


if __name__ == "__main__":
    sys.exit(main())
