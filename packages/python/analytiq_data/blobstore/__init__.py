"""Blob storage: document files, OCR output and flow files in S3 or on a local disk, each with a
row in the ``blobs`` collection (docs/blob_storage_backend_plan.md). The app calls ``write_blob``, ``read_blob``,
``remove_blob`` and ``remove_blobs_by_prefix`` (``files.py``)."""

from .base import (
    GRIDFS_BUCKETS,
    BlobInfo,
    BlobNotFoundError,
    BlobStore,
    BlobStoreError,
    KeyedStore,
    env_segment,
    ocr_doc_id,
    sha256_hex,
)
from .check import check_store
from .factory import (
    close_clients,
    configured_backend,
    describe_configured_store,
    make_blob_store,
    make_local_store,
    make_s3_store,
)
from . import registry
from .files import (
    check_store_at_startup,
    find_metadata,
    get_store,
    native_location,
    read_blob,
    remove_blob,
    remove_blobs_by_prefix,
    require_store,
    require_store_or_explain,
    resolve_owner,
    write_blob,
)
from .local import LocalBlobStore
from .registry import delete_blob, delete_blob_prefix, find_blob, load_blob, save_blob, sweep
from .s3 import S3BlobStore

__all__ = [
    "GRIDFS_BUCKETS",
    "BlobInfo",
    "BlobNotFoundError",
    "BlobStore",
    "BlobStoreError",
    "KeyedStore",
    "LocalBlobStore",
    "S3BlobStore",
    "check_store",
    "check_store_at_startup",
    "delete_blob",
    "delete_blob_prefix",
    "find_blob",
    "find_metadata",
    "get_store",
    "native_location",
    "read_blob",
    "remove_blob",
    "remove_blobs_by_prefix",
    "require_store",
    "require_store_or_explain",
    "resolve_owner",
    "write_blob",
    "load_blob",
    "registry",
    "save_blob",
    "sweep",
    "close_clients",
    "configured_backend",
    "describe_configured_store",
    "env_segment",
    "make_blob_store",
    "make_local_store",
    "make_s3_store",
    "ocr_doc_id",
    "sha256_hex",
]
