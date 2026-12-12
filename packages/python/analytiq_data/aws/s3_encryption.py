"""Server-side encryption headers for S3 uploads (docs/aws_region_support_plan.md, section 4).

Only needed when a bucket policy requires them; a bucket with default encryption (SSE-S3 or SSE-KMS)
encrypts uploads without headers.

- ``AWS_S3_SSE``: ``aws:kms`` or ``AES256``, sent as ``ServerSideEncryption``.
- ``AWS_S3_SSE_KMS_KEY_ID``: the KMS key (ID, ARN or alias), sent as ``SSEKMSKeyId``; only with
  ``AWS_S3_SSE=aws:kms``.
"""

from __future__ import annotations

import os

__all__ = ["s3_encryption_kwargs"]


def s3_encryption_kwargs() -> dict:
    """Extra ``put_object`` arguments from ``AWS_S3_SSE`` / ``AWS_S3_SSE_KMS_KEY_ID`` (empty if unset)."""
    sse = (os.getenv("AWS_S3_SSE") or "").strip()
    if not sse:
        return {}
    kwargs = {"ServerSideEncryption": sse}
    key_id = (os.getenv("AWS_S3_SSE_KMS_KEY_ID") or "").strip()
    if key_id and sse == "aws:kms":
        kwargs["SSEKMSKeyId"] = key_id
    return kwargs
