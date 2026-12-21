"""
Upload-time policy: whether to enqueue OCR and/or LLM on document upload. (A document uploaded with a
kept tag is indexed for the knowledge base through ``ad.kb.kept.tags_changed``, which runs OCR itself.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bson import ObjectId

import analytiq_data as ad

OCR_REQUIRED_MESSAGE = "OCR required but not run for this document"

@dataclass(frozen=True)
class UploadPipelinePolicy:
    needs_ocr: bool
    needs_llm: bool


async def _any_tagged_prompt_exists(db, tag_ids: list[str]) -> bool:
    if not tag_ids:
        return False
    pipeline: list[dict[str, Any]] = [
        {"$match": {"tag_ids": {"$in": tag_ids}}},
        {"$sort": {"prompt_version": -1, "_id": -1}},
        {"$group": {"_id": "$prompt_id", "doc": {"$first": "$$ROOT"}}},
        {"$limit": 1},
        {"$project": {"_id": 1}},
    ]
    rows = await db.prompt_revisions.aggregate(pipeline).to_list(1)
    return bool(rows)


async def _any_tagged_prompt_needs_ocr_text(db, tag_ids: list[str]) -> bool:
    if not tag_ids:
        return False
    pipeline: list[dict[str, Any]] = [
        {"$match": {"tag_ids": {"$in": tag_ids}}},
        {"$sort": {"prompt_version": -1, "_id": -1}},
        {"$group": {"_id": "$prompt_id", "doc": {"$first": "$$ROOT"}}},
        {"$replaceRoot": {"newRoot": "$doc"}},
        {
            "$match": {
                "$or": [
                    {"include.ocr_text": True},
                    {"include.ocr_text": {"$exists": False}},
                    {"include": {"$exists": False}},
                ]
            }
        },
        {"$limit": 1},
        {"$project": {"_id": 1}},
    ]
    rows = await db.prompt_revisions.aggregate(pipeline).to_list(1)
    return bool(rows)


async def resolve_upload_pipeline_policy(
    analytiq_client,
    team_id: str,
    tag_ids: list[str],
    file_name: str,
    *,
    cache: dict[tuple[str, frozenset[str], bool], UploadPipelinePolicy] | None = None,
) -> UploadPipelinePolicy:
    """
    Decide which upload pipeline queues to enqueue for one document.

    ``cache`` is optional per-request dict keyed by ``(team_id, frozenset(tag_ids), ocr_supported)``.
    """
    ocr_sup = ad.common.doc.ocr_supported(file_name)
    key = (team_id, frozenset(tag_ids), ocr_sup)
    store: dict[tuple[str, frozenset[str], bool], UploadPipelinePolicy] = (
        {} if cache is None else cache
    )
    if key in store:
        return store[key]

    db = ad.common.get_async_db(analytiq_client)
    tagged_prompts = await _any_tagged_prompt_exists(db, tag_ids)

    if not ocr_sup:
        policy = UploadPipelinePolicy(
            needs_ocr=False,
            needs_llm=tagged_prompts,
        )
        store[key] = policy
        return policy

    needs_ocr = await _any_tagged_prompt_needs_ocr_text(db, tag_ids)

    policy = UploadPipelinePolicy(
        needs_ocr=needs_ocr,
        needs_llm=tagged_prompts,
    )
    store[key] = policy
    return policy


async def document_needs_upload_ocr(
    analytiq_client,
    team_id: str,
    tag_ids: list[str],
    file_name: str,
    *,
    cache: dict[tuple[str, frozenset[str], bool], UploadPipelinePolicy] | None = None,
) -> bool:
    policy = await resolve_upload_pipeline_policy(
        analytiq_client, team_id, tag_ids, file_name, cache=cache
    )
    return policy.needs_ocr


async def any_selected_prompt_needs_ocr_text(
    analytiq_client,
    prompt_revids: list[str],
) -> bool:
    for revid in prompt_revids:
        cfg = await ad.common.get_prompt_group_config(analytiq_client, revid)
        if cfg.get("include", {}).get("ocr_text", True):
            return True
    return False


async def ocr_available_for_document(
    analytiq_client,
    document_id: str,
    file_name: str,
) -> bool:
    if not ad.common.doc.ocr_supported(file_name):
        return True
    metadata = await ad.ocr.get_ocr_metadata(analytiq_client, document_id)
    return metadata is not None
