"""Blob storage: document files, OCR output and flow files in S3 or on a local disk, each with a
row in the ``blobs`` collection (docs/blob_storage_backend_plan.md). Not used by the app yet
(phase 1)."""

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
    configured_backend,
    describe_configured_store,
    make_blob_store,
    make_local_store,
    make_s3_store,
)
from . import registry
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
    "delete_blob",
    "delete_blob_prefix",
    "find_blob",
    "load_blob",
    "registry",
    "save_blob",
    "sweep",
    "configured_backend",
    "describe_configured_store",
    "env_segment",
    "make_blob_store",
    "make_local_store",
    "make_s3_store",
    "ocr_doc_id",
    "sha256_hex",
]
