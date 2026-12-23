"""What every blob store does, whatever its backend (docs/blob_storage_backend_plan.md).

A store holds one install's files under ``prefix`` (``<env>/``) and refuses keys outside it. The
key layout is doc-router-delta's, team first::

    <env>/teams/<team_id>/docs/<doc_id>/<file_name>        files (original upload, PDF rendition)
    <env>/teams/<team_id>/docs/<doc_id>/ocr/<part>          ocr (json, text, text_page_<n>)
    <env>/teams/<team_id>/flows/<execution_id>/...          flow_blobs
    <env>/teams/<team_id>/flows/pins/<flow_revid>/...       flow_pins

The keys MongoDB stores (``docs.mongo_file_name``, the OCR key names, ``BinaryRef.storage_id``)
stay as they were with GridFS: ``store_key`` maps ``(team, GridFS bucket, key)`` to the store's
key, so no stored document is rewritten.

A store moves bytes only, as doc-router-delta's does. What is known about a file (its content
type, size, SHA-256 and the metadata GridFS kept with it) is its row in the ``blobs`` collection
(``registry.py``).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

_ENV_SEGMENT = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_ID_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_OCR_KEY = re.compile(r"^(?P<doc>[A-Za-z0-9_-]+?)_(?P<part>json|list|text(?:_page_\d+)?)$")

# The GridFS buckets the store replaces.
GRIDFS_BUCKETS = ("files", "ocr", "flow_blobs", "flow_pins")


class BlobStoreError(RuntimeError):
    """The blob store could not complete an operation."""


class BlobNotFoundError(BlobStoreError):
    """The file does not exist."""


def env_segment(env: str) -> str:
    """``ENV`` written as the first part of every key: lowercase, ``_`` turned into ``-``.

    Refused unless it is a short plain name, since it starts every key: ``ENV=prod`` gives
    ``prod/``, the tests' ``pytest_gw0`` gives ``pytest-gw0/``."""
    segment = (env or "").strip().lower().replace("_", "-")
    if not _ENV_SEGMENT.match(segment):
        raise BlobStoreError(
            f"ENV={env!r} cannot start a blob store key: it must be letters, digits, '-' or '_', "
            "start with a letter and be at most 32 characters"
        )
    return segment


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class BlobInfo:
    """What the store itself can say of a file."""

    size: int
    last_modified: datetime | None = None
    sha256: str | None = None  # hex; set by ``put``, which computes it


@runtime_checkable
class BlobStore(Protocol):
    """One install's files under ``prefix``, on one backend."""

    backend: str  # "s3" or "local"
    env: str
    prefix: str

    def describe(self) -> str:
        """Where the files are, for logs and commands: ``s3://<bucket>/<env>/`` or
        ``local:<root>/<env>/``."""
        ...

    async def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> BlobInfo:
        """Write a file whole, replacing any file at ``key``; returns its size and SHA-256."""
        ...

    async def get(self, key: str) -> bytes:
        """The bytes; ``BlobNotFoundError`` when missing."""
        ...

    async def stat(self, key: str) -> BlobInfo | None:
        """Size and last change, or None when missing."""
        ...

    async def sha256(self, key: str) -> str:
        """The file's SHA-256 (hex): S3's stored checksum when it has one, else the bytes hashed."""
        ...

    async def get_range(self, key: str, start: int, end: int) -> bytes:
        """Bytes ``start`` to ``end``, inclusive."""
        ...

    async def open_stream(self, key: str, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
        """The bytes in chunks; a missing file raises before the first chunk."""
        ...

    async def delete(self, key: str) -> None:
        """A missing file is not an error."""
        ...

    async def delete_prefix(self, prefix: str) -> int:
        """Delete everything under a prefix ending with ``/``; returns how many files."""
        ...

    def iter_keys(self, prefix: str) -> AsyncIterator[str]:
        """Every key under ``prefix`` (ending with ``/``), in no particular order."""
        ...

    def native_location(self, key: str) -> tuple[str, str] | None:
        """``(bucket, key)`` where an AWS service (Textract) can read the file itself: S3 only."""
        ...


class KeyedStore:
    """The keys of a store, shared by every backend: built from the prefix, checked against it."""

    def __init__(self, env: str) -> None:
        self.env = env_segment(env)
        self.prefix = f"{self.env}/"

    # -- keys --------------------------------------------------------------------------------

    def team_prefix(self, team_id: str) -> str:
        """Everything of a team."""
        return f"{self.prefix}teams/{_id(team_id, 'team id')}/"

    def doc_prefix(self, team_id: str, doc_id: str) -> str:
        """Everything of a document: its files and its OCR output."""
        return f"{self.team_prefix(team_id)}docs/{_id(doc_id, 'document id')}/"

    def doc_key(self, team_id: str, doc_id: str, file_name: str) -> str:
        """A document's file (``files``): the original upload or the PDF rendition."""
        return f"{self.doc_prefix(team_id, doc_id)}{_name(file_name)}"

    def ocr_key(self, team_id: str, doc_id: str, part: str) -> str:
        """A document's OCR output (``ocr``): ``json``, ``text`` or ``text_page_<n>``."""
        return f"{self.doc_prefix(team_id, doc_id)}ocr/{_name(part)}"

    def flow_prefix(self, team_id: str) -> str:
        """A team's flow files: run files and pinned files."""
        return f"{self.team_prefix(team_id)}flows/"

    def flow_key(self, team_id: str, key: str) -> str:
        """A run's file (``flow_blobs``), from its GridFS key ``<execution_id>/...``."""
        return f"{self.flow_prefix(team_id)}{_path(key)}"

    def pin_key(self, team_id: str, key: str) -> str:
        """A pinned file (``flow_pins``), from its GridFS key ``pin/<flow_revid>/...``."""
        if not key.startswith("pin/"):
            raise BlobStoreError(f"Not a pinned file key: {key!r}")
        return f"{self.flow_prefix(team_id)}pins/{_path(key[len('pin/'):])}"

    def store_key(self, team_id: str, bucket: str, key: str, doc_id: str | None = None) -> str:
        """The store's key for a file known by its GridFS bucket and key.

        ``files`` keys are file names (``<doc_id><ext>``): ``doc_id`` is the document's id, which
        the caller knows; ``ocr`` keys carry it (``<doc_id>_json``)."""
        if bucket == "files":
            if not doc_id:
                raise BlobStoreError("A document's file needs its document id")
            return self.doc_key(team_id, doc_id, key)
        if bucket == "ocr":
            m = _OCR_KEY.match(key)
            if not m:
                raise BlobStoreError(f"Not an OCR key: {key!r}")
            return self.ocr_key(team_id, m["doc"], m["part"])
        if bucket == "flow_blobs":
            return self.flow_key(team_id, key)
        if bucket == "flow_pins":
            return self.pin_key(team_id, key)
        raise BlobStoreError(f"Unknown blob bucket: {bucket!r}")

    # -- checks ------------------------------------------------------------------------------

    def _check(self, key: str) -> None:
        if not key.startswith(self.prefix) or key == self.prefix:
            raise BlobStoreError(f"Key is outside the {self.env!r} environment: {key!r}")

    def _check_prefix(self, prefix: str) -> None:
        """A prefix inside the environment, or the environment's own (everything in the store)."""
        if not prefix.startswith(self.prefix):
            raise BlobStoreError(f"Prefix is outside the {self.env!r} environment: {prefix!r}")
        if not prefix.endswith("/"):
            raise BlobStoreError("A prefix must end with /")


def ocr_doc_id(key: str) -> str | None:
    """The document id in an ``ocr`` key (``<doc_id>_json``), or None."""
    m = _OCR_KEY.match(key)
    return m["doc"] if m else None


def _id(value: str, what: str) -> str:
    value = str(value)
    if not _ID_SEGMENT.match(value):
        raise BlobStoreError(f"Not a valid {what}: {value!r}")
    return value


def _name(value: str) -> str:
    """One path segment: no separators, no ``.``/``..``."""
    if not value or "/" in value or "\\" in value or value in (".", "..") or "\0" in value:
        raise BlobStoreError(f"Not a valid file name: {value!r}")
    return value


def _path(value: str) -> str:
    """A relative path of segments."""
    parts = value.split("/")
    for p in parts:
        _name(p)
    return value
