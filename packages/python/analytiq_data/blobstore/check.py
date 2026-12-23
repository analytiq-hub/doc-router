"""The blob store's setup check: write, read back and delete a file under ``<env>/setup-check/``."""

from __future__ import annotations

import uuid

from .base import BlobStore, sha256_hex


async def check_store(store: BlobStore) -> tuple[bool, str]:
    """``(ok, detail)``: whether the app can write, read and delete files in its store."""
    key = f"{store.prefix}setup-check/{uuid.uuid4().hex}"
    body = b"DocRouter blob store check"
    where = store.describe()
    try:
        await store.put(key, body, "text/plain")
    except Exception as e:
        return False, f"could not write to {where}: {e}"

    problem = None
    try:
        data = await store.get(key)
        if data != body or await store.sha256(key) != sha256_hex(body):
            problem = f"a file written to {where} read back different"
    except Exception as e:
        problem = f"wrote to {where} but could not read it back: {e}"

    try:
        await store.delete(key)
    except Exception as e:
        return False, problem or f"wrote and read {where} but could not delete the test file: {e}"
    if problem:
        return False, problem
    return True, f"wrote, read and deleted a test file in {where}"
