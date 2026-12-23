"""Blob store moves (a project script: ``uv run blobstore ...``).

    uv run blobstore migrate --from gridfs --to s3|local    copy GridFS files to the store
    uv run blobstore migrate --from local --to s3            copy one store to another
    uv run blobstore status [--from gridfs|local|s3]         what is copied and what is left
    uv run blobstore purge --from gridfs                     delete what the store in use holds

The settings are the repository's ``.env`` (``MONGODB_URI``, ``ENV``, ``BLOB_BACKEND``,
``AWS_S3_BUCKET_NAME``, ``LOCAL_BLOB_ROOT``), overridden by the shell's environment. The commands
are ``analytiq_data/blobstore/cli.py``, which a container runs as
``python -m analytiq_data.blobstore.cli``. See docs/blob_storage_backend_plan.md.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "packages" / "python"
BACKUPS = ROOT / "backups"
RECENT_BACKUP_SECS = 24 * 3600


def _recent_backup() -> Path | None:
    if not BACKUPS.is_dir():
        return None
    dumps = [p for p in BACKUPS.iterdir() if p.is_dir() and (p / "manifest.json").exists()]
    newest = max(dumps, key=lambda p: p.stat().st_mtime, default=None)
    if newest is not None and time.time() - newest.stat().st_mtime < RECENT_BACKUP_SECS:
        return newest
    return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        from dotenv import load_dotenv
    except ImportError:
        sys.exit("[blobstore] python-dotenv is not installed in .venv; run `uv run init` first.")
    load_dotenv(ROOT / ".env", override=False)
    sys.path.insert(0, str(PYTHON_DIR))
    if argv[:1] == ["purge"] and "--dry-run" not in argv and _recent_backup() is None:
        print("[blobstore] no backup from the last day in backups/: consider `uv run db backup dev` first", flush=True)
    from analytiq_data.blobstore.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
