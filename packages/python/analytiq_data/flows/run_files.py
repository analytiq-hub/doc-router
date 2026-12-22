from __future__ import annotations

"""Deleting flow executions with their files, for every path that does it.

A run's files are the ``flow_blobs`` under ``{execution_id}/`` (a sub-flow's under
``{parent}/sub/{id}/``). A resumed run starts from a copy of its source's ``run_data``, so its
file refs still point under the source's prefix. Deleting the source while its resume stays
would leave the resume with refs to nothing. Instead, the source hands its prefixes to the
resume (``inherited_file_runs``), and they are deleted with the resume.
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId

import analytiq_data as ad

logger = logging.getLogger(__name__)

_DELETE_CONCURRENCY = 8


async def delete_flow_executions(analytiq_client, db, query: dict[str, Any]) -> int:
    """Delete the executions matching ``query`` and their files; returns how many rows.

    The caller chooses which rows (finished ones: a running row is still writing files). A row
    whose resume (``resumed_by``, followed through rows deleted together) is kept hands its files
    to that resume instead of deleting them; rows that pointed at it as their resume now point at
    its heir, so a later delete of theirs hands over too.
    """
    docs = await db.flow_executions.find(
        query, {"_id": 1, "resumed_by": 1, "inherited_file_runs": 1}
    ).to_list(None)
    if not docs:
        return 0
    heirs = {str(d["_id"]): _str_or_none(d.get("resumed_by")) for d in docs}
    sem = asyncio.Semaphore(_DELETE_CONCURRENCY)

    async def _delete_one(doc: dict[str, Any]) -> None:
        exec_id = str(doc["_id"])
        prefixes = [exec_id] + [str(p) for p in doc.get("inherited_file_runs") or [] if p]
        heir = _final_heir(exec_id, heirs)
        async with sem:
            if heir and await _hand_files_to(db, heir, exec_id, prefixes):
                await db.flow_executions.delete_one({"_id": doc["_id"]})
                return
            for prefix in prefixes:
                await ad.mongodb.blob.delete_blobs_by_prefix_async(
                    analytiq_client, bucket="flow_blobs", prefix=f"{prefix}/"
                )
            await db.flow_executions.delete_one({"_id": doc["_id"]})

    await asyncio.gather(*(_delete_one(d) for d in docs))
    return len(docs)


def _str_or_none(value: Any) -> str | None:
    s = str(value).strip() if value else ""
    return s or None


def _final_heir(exec_id: str, heirs: dict[str, str | None]) -> str | None:
    """The first resume down the chain that is not deleted in the same call."""
    seen = {exec_id}
    heir = heirs.get(exec_id)
    while heir and heir in heirs:
        if heir in seen:
            return None
        seen.add(heir)
        heir = heirs[heir]
    return heir


async def _hand_files_to(db, heir: str, exec_id: str, prefixes: list[str]) -> bool:
    """Give ``prefixes`` to the resume ``heir``; False when it no longer exists."""
    try:
        heir_oid = ObjectId(heir)
    except Exception:
        return False
    res = await db.flow_executions.update_one(
        {"_id": heir_oid},
        {"$addToSet": {"inherited_file_runs": {"$each": prefixes}}},
    )
    if res.matched_count == 0:
        return False
    await db.flow_executions.update_many({"resumed_by": exec_id}, {"$set": {"resumed_by": heir}})
    logger.info(f"Flow execution {exec_id} deleted; its files go to its resume {heir}")
    return True


async def cleanup_flow_scratch(db) -> int:
    """Remove editor test-webhook listeners that expired (``/webhook-test/listen``, two hours).

    An expired listener already answers 404; this drops its stored graph, and the route row when
    nothing else (a production leaf) uses it. Trigger tick leases expire by their TTL index.
    Returns how many listeners were removed."""
    now = datetime.now(UTC)
    res = await db.flow_webhook_routes.update_many(
        {"test.expires_at": {"$lt": now}}, {"$unset": {"test": ""}}
    )
    await db.flow_webhook_routes.delete_many(
        {"production": {"$not": {"$type": "object"}}, "test": {"$not": {"$type": "object"}}}
    )
    return res.modified_count
