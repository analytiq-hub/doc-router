"""The local-disk blob store, ported from doc-router-delta's ``local.py``.

A key is a path under ``LOCAL_BLOB_ROOT``: ``<root>/<env>/teams/<team>/docs/...``. Every process
that reads or writes files (the backend, the workers) must see the same root: one host's disk, a
Docker volume, an NFS or SMB share, or a Kubernetes ``ReadWriteMany`` volume.

* A write goes to a temporary file in the target's folder and is renamed into place, so a reader
  never sees half a file.
* A key that would resolve outside the root (``..``, an absolute path, a drive) is refused.
* Deleting removes the folders left empty, up to ``<root>/<env>/``.

File I/O runs in worker threads.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from .base import BlobInfo, BlobNotFoundError, BlobStoreError, KeyedStore, sha256_hex

_TEMP_PREFIX = ".tmp-"
# Windows refuses to replace a file another handle has open; such a reader is gone in moments.
_REPLACE_ATTEMPTS = 5
_REPLACE_WAIT_SECS = 0.1


class LocalBlobStore(KeyedStore):
    """The files under ``<root>/<env>/``."""

    backend = "local"

    def __init__(self, root: str | Path, env: str) -> None:
        super().__init__(env)
        self.root = Path(root).resolve()

    def describe(self) -> str:
        return f"local:{self.root.as_posix()}/{self.prefix}"

    # -- paths -------------------------------------------------------------------------------

    def _path(self, key: str) -> Path:
        """The file of a key, checked against the prefix and the root."""
        self._check(key)
        parts = key.rstrip("/").split("/")
        if any(p in ("", ".", "..") or "\\" in p or ":" in p or "\0" in p for p in parts):
            raise BlobStoreError(f"Not a valid key: {key!r}")
        if parts[-1].startswith(_TEMP_PREFIX):
            raise BlobStoreError(f"Not a valid key: {key!r}")
        path = self.root.joinpath(*parts)
        if not path.resolve().is_relative_to(self.root):
            raise BlobStoreError(f"Not a valid key: {key!r}")
        return path

    def _prefix_path(self, prefix: str) -> Path:
        """The folder of a prefix (``…/``), which may be the whole store (``<env>/``)."""
        self._check_prefix(prefix)
        parts = prefix.rstrip("/").split("/")
        if any(p in ("", ".", "..") or "\\" in p or ":" in p or "\0" in p for p in parts):
            raise BlobStoreError(f"Not a valid prefix: {prefix!r}")
        path = self.root.joinpath(*parts)
        if not path.resolve().is_relative_to(self.root):
            raise BlobStoreError(f"Not a valid prefix: {prefix!r}")
        return path

    def _top(self) -> Path:
        return self.root.joinpath(*self.prefix.rstrip("/").split("/"))

    def _prune(self, folder: Path) -> None:
        """Remove empty folders from ``folder`` up to the store's prefix."""
        top = self._top()
        while folder != top and folder.is_relative_to(top):
            try:
                folder.rmdir()
            except OSError:  # not empty, or already gone
                return
            folder = folder.parent

    # -- writing -----------------------------------------------------------------------------

    def _write_file(self, path: Path, data: bytes) -> None:
        for attempt in range(2):  # a folder pruned between mkdir and the write: once more
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                handle, temp = tempfile.mkstemp(prefix=_TEMP_PREFIX, dir=path.parent)
            except FileNotFoundError:
                if attempt:
                    raise
                continue
            try:
                with os.fdopen(handle, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                _replace(temp, path)
            except BaseException:
                Path(temp).unlink(missing_ok=True)
                raise
            return

    async def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> BlobInfo:
        path = self._path(key)
        try:
            await asyncio.to_thread(self._write_file, path, data)
        except OSError as e:
            raise BlobStoreError(f"Could not write {key}: {type(e).__name__}: {e}") from e
        return BlobInfo(size=len(data), last_modified=datetime.now(UTC), sha256=sha256_hex(data))

    # -- reading -----------------------------------------------------------------------------

    async def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as e:
            raise BlobNotFoundError(key) from e
        except OSError as e:
            raise BlobStoreError(f"Could not read {key}: {e}") from e

    async def stat(self, key: str) -> BlobInfo | None:
        path = self._path(key)

        def look() -> BlobInfo | None:
            try:
                st = path.stat()
            except (FileNotFoundError, NotADirectoryError):
                return None
            if path.is_dir():
                return None
            return BlobInfo(size=st.st_size, last_modified=datetime.fromtimestamp(st.st_mtime, UTC))

        try:
            return await asyncio.to_thread(look)
        except OSError as e:
            raise BlobStoreError(f"Could not look at {key}: {e}") from e

    async def sha256(self, key: str) -> str:
        path = self._path(key)

        def digest() -> str:
            h = hashlib.sha256()
            with path.open("rb") as f:
                while chunk := f.read(1024 * 1024):
                    h.update(chunk)
            return h.hexdigest()

        try:
            return await asyncio.to_thread(digest)
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as e:
            raise BlobNotFoundError(key) from e
        except OSError as e:
            raise BlobStoreError(f"Could not read {key}: {e}") from e

    async def get_range(self, key: str, start: int, end: int) -> bytes:
        path = self._path(key)

        def read() -> bytes:
            with path.open("rb") as f:
                f.seek(start)
                return f.read(end - start + 1)

        try:
            return await asyncio.to_thread(read)
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as e:
            raise BlobNotFoundError(key) from e
        except OSError as e:
            raise BlobStoreError(f"Could not read {key}: {e}") from e

    async def open_stream(self, key: str, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
        path = self._path(key)
        try:
            f = await asyncio.to_thread(path.open, "rb")
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as e:
            raise BlobNotFoundError(key) from e
        except OSError as e:
            raise BlobStoreError(f"Could not read {key}: {e}") from e

        async def chunks() -> AsyncIterator[bytes]:
            try:
                while chunk := await asyncio.to_thread(f.read, chunk_size):
                    yield chunk
            finally:
                f.close()

        return chunks()

    async def iter_keys(self, prefix: str) -> AsyncIterator[str]:
        folder = self._prefix_path(prefix)

        def walk() -> list[str]:
            if not folder.is_dir():
                return []
            out = []
            for p in folder.rglob("*"):
                if not p.is_file() or p.name.startswith(_TEMP_PREFIX):
                    continue
                out.append(p.relative_to(self.root).as_posix())
            return out

        for key in await asyncio.to_thread(walk):
            yield key

    # -- deleting ----------------------------------------------------------------------------

    def _unlink(self, path: Path) -> None:
        path.unlink(missing_ok=True)
        self._prune(path.parent)

    async def delete(self, key: str) -> None:
        path = self._path(key)
        try:
            await asyncio.to_thread(self._unlink, path)
        except (IsADirectoryError, NotADirectoryError):
            return
        except OSError as e:
            raise BlobStoreError(f"Could not delete {key}: {e}") from e

    async def delete_prefix(self, prefix: str) -> int:
        folder = self._prefix_path(prefix)

        def run() -> int:
            if not folder.is_dir():
                return 0
            count = sum(1 for p in folder.rglob("*") if p.is_file() and not p.name.startswith(_TEMP_PREFIX))
            shutil.rmtree(folder)
            self._prune(folder.parent)
            return count

        try:
            return await asyncio.to_thread(run)
        except FileNotFoundError:
            return 0
        except OSError as e:
            raise BlobStoreError(f"Could not delete {prefix}: {e}") from e

    def native_location(self, key: str) -> tuple[str, str] | None:
        self._path(key)
        return None


def _replace(temp: str, path: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            if attempt + 1 == _REPLACE_ATTEMPTS:
                raise
            time.sleep(_REPLACE_WAIT_SECS * (attempt + 1))
