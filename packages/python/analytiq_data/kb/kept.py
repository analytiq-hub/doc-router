"""Kept tags: the documents each kept tag keeps indexed (the knowledge base plan; delta's
``app/kb_kept.py``).

``kb_config.kept_tags`` lists tags with a page limit. For each, **the earliest tagged documents that
fit** are pinned (``kb_pins``): taken in the order they got the tag (``docs.tag_dates.<tag>``, else the
upload date, then id), each if its pages fit what is left of the tag's limit **and** of the team's
``kept_total_page_limit`` (a document another tag already pins costs the total nothing); one that does
not fit is skipped and the next is tried. A pinned document is indexed (a ``kb_index`` job is queued)
and never evicted. Tagging is never refused: a document that does not fit waits.

Pins are stable: a document keeps its place until it loses the tag, the tag stops being kept, a limit
shrinks (the latest tagged go first), or its pages grow past the limit. When pages are freed the
waiting documents are offered them in order. ``rebalance`` puts every kept tag right; ``tags_changed``
does the cheap part for the one document a tag edit touches.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId

from .config import KbConfig, KeptTag
from .index import needs_index, queue_index, team_kb_config
from .service import _not_ready, _pages, _rows

logger = logging.getLogger(__name__)

TAG_DOC_FIELDS = {"_id": 1, "page_count": 1, "pdf_file_name": 1, "user_file_name": 1, "upload_date": 1, "tag_dates": 1}


def _db(analytiq_client):
    return analytiq_client.mongodb_async[analytiq_client.env]


def _order(doc: dict, tag_id: str):
    when = (doc.get("tag_dates") or {}).get(tag_id) or doc.get("upload_date") or datetime.min
    if isinstance(when, datetime) and when.tzinfo:
        when = when.replace(tzinfo=None)
    return (when, str(doc["_id"]))


async def _tag_docs(analytiq_client, team_id: str, tag_id: str) -> list[dict]:
    """The tag's documents, in the order they got it."""
    docs = await _db(analytiq_client).docs.find({"team_id": team_id, "tag_ids": tag_id}, TAG_DOC_FIELDS).to_list(None)
    return sorted(docs, key=lambda d: _order(d, tag_id))


async def _pins(analytiq_client, team_id: str) -> list[dict]:
    return await _db(analytiq_client).kb_pins.find({"team_id": team_id}).to_list(None)


async def _page_counts(analytiq_client, doc_ids: Iterable[str]) -> dict[str, int]:
    ids = [ObjectId(d) for d in set(doc_ids) if ObjectId.is_valid(d)]
    if not ids:
        return {}
    return {str(d["_id"]): _pages(d) async for d in _db(analytiq_client).docs.find({"_id": {"$in": ids}}, {"page_count": 1})}


async def _used(analytiq_client, team_id: str) -> tuple[dict[str, int], int, dict[str, set[str]]]:
    """The pages pinned by each kept tag, by all of them (each document once), and the pins by tag."""
    pins = await _pins(analytiq_client, team_id)
    pages = await _page_counts(analytiq_client, [p["document_id"] for p in pins])
    by_tag: dict[str, set[str]] = {}
    for p in pins:
        by_tag.setdefault(p["tag_id"], set()).add(p["document_id"])
    per_tag = {tag: sum(pages.get(d, 1) for d in docs) for tag, docs in by_tag.items()}
    total = sum(pages.get(d, 1) for d in {p["document_id"] for p in pins})
    return per_tag, total, by_tag


async def _fill_tag(
    analytiq_client, team_id: str, tag_id: str, limit: int, total_limit: int, only_docs: set[str] | None = None
) -> list[str]:
    """Pin the tag's earliest tagged unpinned documents that fit; returns those pinned."""
    per_tag, total_used, by_tag = await _used(analytiq_client, team_id)
    tag_room = limit - per_tag.get(tag_id, 0)
    total_room = total_limit - total_used
    if tag_room <= 0:
        return []
    pinned_anywhere = set().union(*by_tag.values()) if by_tag else set()
    pinned_here = by_tag.get(tag_id, set())
    pinned: list[str] = []
    now = datetime.now(UTC)
    for doc in await _tag_docs(analytiq_client, team_id, tag_id):
        doc_id = str(doc["_id"])
        if doc_id in pinned_here or _not_ready(doc) or (only_docs is not None and doc_id not in only_docs):
            continue
        pages = _pages(doc)
        cost = 0 if doc_id in pinned_anywhere else pages
        if pages > tag_room or cost > total_room:
            continue  # does not fit: skipped, the next is tried
        await _db(analytiq_client).kb_pins.update_one(
            {"team_id": team_id, "tag_id": tag_id, "document_id": doc_id},
            {"$setOnInsert": {"pinned_at": now}},
            upsert=True,
        )
        tag_room -= pages
        total_room -= cost
        pinned_anywhere.add(doc_id)
        pinned.append(doc_id)
        if tag_room <= 0:
            break
    return pinned


async def _has_waiting(analytiq_client, team_id: str, tag_id: str, except_docs: set[str]) -> bool:
    """Whether the tag has tagged documents, other than these, that are not pinned under it."""
    pinned = set(await _db(analytiq_client).kb_pins.distinct("document_id", {"team_id": team_id, "tag_id": tag_id}))
    async for doc in _db(analytiq_client).docs.find({"team_id": team_id, "tag_ids": tag_id}, {"_id": 1}):
        doc_id = str(doc["_id"])
        if doc_id not in pinned and doc_id not in except_docs:
            return True
    return False


async def _index_pinned(analytiq_client, team_id: str, doc_ids: list[str]) -> None:
    """Queue the index of the pinned documents that have none (or whose passages were evicted)."""
    ids = list(dict.fromkeys(doc_ids))
    if not ids:
        return
    rows = await _rows(analytiq_client, ids)
    await queue_index(analytiq_client, team_id, [d for d in ids if needs_index(rows.get(d))])


async def kb_for_tags(analytiq_client, team_id: str, doc_ids: Iterable[str], tag_ids: Iterable[str], cfg: KbConfig | None = None) -> int:
    """Documents just got these tags: pin the ones that fit under a kept tag among them, and queue
    their index. Returns how many were pinned."""
    docs, tags = set(doc_ids), set(tag_ids)
    if not docs or not tags:
        return 0
    cfg = cfg or await team_kb_config(analytiq_client, team_id)
    pinned: list[str] = []
    for k in [k for k in cfg.kept_tags if k.tag_id in tags]:
        # Documents tagged earlier may be waiting while room was freed with no rebalance: they come
        # before the new ones, so the tag is filled from the start. With none waiting, only the new
        # documents need looking at.
        only = None if await _has_waiting(analytiq_client, team_id, k.tag_id, docs) else docs
        pinned += await _fill_tag(analytiq_client, team_id, k.tag_id, cfg.limit_for(k), cfg.kept_total_page_limit, only)
    await _index_pinned(analytiq_client, team_id, pinned)
    return len(pinned)


async def kb_tags_removed(analytiq_client, team_id: str, doc_id: str, tag_ids: Iterable[str]) -> None:
    """A document lost these tags: unpin it for the kept ones among them and offer the pages freed to
    the documents waiting under those tags."""
    cfg = await team_kb_config(analytiq_client, team_id)
    gone = set(tag_ids)
    removed = [k for k in cfg.kept_tags if k.tag_id in gone]
    if not removed:
        return
    await _db(analytiq_client).kb_pins.delete_many(
        {"team_id": team_id, "document_id": doc_id, "tag_id": {"$in": [k.tag_id for k in removed]}}
    )
    pinned: list[str] = []
    for k in removed:
        pinned += await _fill_tag(analytiq_client, team_id, k.tag_id, cfg.limit_for(k), cfg.kept_total_page_limit)
    await _index_pinned(analytiq_client, team_id, pinned)


async def tags_changed(analytiq_client, team_id: str, doc_id: str, old_tag_ids: Iterable[str], new_tag_ids: Iterable[str]) -> None:
    """A document's tags changed (an edit, an upload): note when each new tag was given, and keep the
    kept tags' pins right. Never fails the caller's change."""
    old, new = set(old_tag_ids or []), set(new_tag_ids or [])
    added, removed = new - old, old - new
    if not added and not removed:
        return
    try:
        update: dict[str, Any] = {}
        now = datetime.now(UTC)
        if added:
            update["$set"] = {f"tag_dates.{t}": now for t in added}
        if removed:
            update["$unset"] = {f"tag_dates.{t}": "" for t in removed}
        await _db(analytiq_client).docs.update_one({"_id": ObjectId(doc_id), "team_id": team_id}, update)
        if removed:
            await kb_tags_removed(analytiq_client, team_id, doc_id, removed)
        if added:
            await kb_for_tags(analytiq_client, team_id, [doc_id], added)
    except Exception as e:
        logger.error(f"{team_id}/{doc_id}: could not update the kept tags after a tag change: {e}")


def _running(docs: list[dict], tag_id: str | None = None) -> list[tuple[str, int]]:
    return [(str(d["_id"]), _pages(d)) for d in docs]


async def rebalance(analytiq_client, team_id: str, cfg: KbConfig | None = None) -> int:
    """Put every kept tag right: drop the pins of tags no longer kept and of documents that lost a tag,
    trim what is over a limit (the latest tagged first), then offer the pages free to the waiting
    documents, in order. Queues the index of what was pinned. Returns how many were."""
    db = _db(analytiq_client)
    cfg = cfg or await team_kb_config(analytiq_client, team_id)
    kept = [k.tag_id for k in cfg.kept_tags]
    await db.kb_pins.delete_many({"team_id": team_id, "tag_id": {"$nin": kept}})
    for k in cfg.kept_tags:
        docs = await _tag_docs(analytiq_client, team_id, k.tag_id)
        tagged = {str(d["_id"]) for d in docs}
        pinned = set(await db.kb_pins.distinct("document_id", {"team_id": team_id, "tag_id": k.tag_id}))
        if pinned - tagged:  # documents that lost the tag (or were deleted)
            await db.kb_pins.delete_many({"team_id": team_id, "tag_id": k.tag_id, "document_id": {"$in": list(pinned - tagged)}})
        # Trim: keep the earliest tagged pinned documents within the limit.
        running = 0
        drop = []
        for doc in docs:
            doc_id = str(doc["_id"])
            if doc_id not in pinned:
                continue
            running += _pages(doc)
            if running > cfg.limit_for(k):
                drop.append(doc_id)
        if drop:
            await db.kb_pins.delete_many({"team_id": team_id, "tag_id": k.tag_id, "document_id": {"$in": drop}})
    # Trim the total: the latest pinned documents go first.
    pins = await _pins(analytiq_client, team_id)
    first_pinned: dict[str, datetime] = {}
    for p in pins:
        at = p.get("pinned_at") or datetime.min
        at = at.replace(tzinfo=None) if isinstance(at, datetime) and at.tzinfo else at
        first_pinned[p["document_id"]] = min(first_pinned.get(p["document_id"], at), at)
    pages = await _page_counts(analytiq_client, first_pinned)
    running = 0
    over = []
    for doc_id in sorted(first_pinned, key=lambda d: (first_pinned[d], d)):
        running += pages.get(doc_id, 1)
        if running > cfg.kept_total_page_limit:
            over.append(doc_id)
    if over:
        await db.kb_pins.delete_many({"team_id": team_id, "document_id": {"$in": over}})
    pinned_now: list[str] = []
    for k in cfg.kept_tags:
        pinned_now += await _fill_tag(analytiq_client, team_id, k.tag_id, cfg.limit_for(k), cfg.kept_total_page_limit)
    await _index_pinned(analytiq_client, team_id, pinned_now)
    return len(pinned_now)


# -- what the settings page shows -----------------------------------------------------------------


async def kept_summary(analytiq_client, team_id: str, cfg: KbConfig) -> dict:
    """Each kept tag's documents and pages: tagged, pinned (kept indexed) and waiting, and the team's
    total against its limit."""
    db = _db(analytiq_client)
    _, total_used, by_tag = await _used(analytiq_client, team_id)
    tags = []
    for k in cfg.kept_tags:
        tag = await db.tags.find_one({"_id": ObjectId(k.tag_id), "team_id": team_id}, {"name": 1}) if ObjectId.is_valid(k.tag_id) else None
        docs = await _tag_docs(analytiq_client, team_id, k.tag_id)
        pinned = by_tag.get(k.tag_id, set())
        rows = await _rows(analytiq_client, [d for d in pinned])
        limit = cfg.limit_for(k)
        entry = {
            "tag_id": k.tag_id,
            "name": (tag or {}).get("name"),
            "page_limit": limit,
            "documents": len(docs),
            "pages": sum(_pages(d) for d in docs),
            "pinned_documents": 0,
            "pinned_pages": 0,
            "indexed_documents": 0,
            "waiting_documents": 0,
            "waiting_pages": 0,
            "too_large_documents": 0,
            "not_ready_documents": 0,
        }
        for doc in docs:
            doc_id = str(doc["_id"])
            pages = _pages(doc)
            if pages > limit:
                entry["too_large_documents"] += 1
            if doc_id in pinned:
                entry["pinned_documents"] += 1
                entry["pinned_pages"] += pages
                if (rows.get(doc_id) or {}).get("completed_at") is not None:
                    entry["indexed_documents"] += 1
            elif _not_ready(doc):
                entry["not_ready_documents"] += 1
            else:
                entry["waiting_documents"] += 1
                entry["waiting_pages"] += pages
        tags.append(entry)
    return {"tags": tags, "pinned_pages": total_used, "total_page_limit": cfg.kept_total_page_limit, "auto_ocr_pages": cfg.auto_ocr_pages}


async def preview(analytiq_client, team_id: str, tag_id: str, page_limit: int, cfg: KbConfig, ocr_seen: dict[str, int] | None = None) -> dict:
    """What keeping the tag with this page limit would do, in the order the documents got it: how many
    would be kept indexed and how many would wait, and the pages OCR would read for the kept ones with
    no OCR result yet. Other tags' pins stay as they are. ``ocr_seen`` collects the documents (and
    pages) this preview would OCR, so several previews can be summed over distinct documents."""
    from .service import _has_ocr

    db = _db(analytiq_client)
    others = await db.kb_pins.find({"team_id": team_id, "tag_id": {"$ne": tag_id}}).to_list(None)
    other_docs = {p["document_id"] for p in others}
    other_pages = await _page_counts(analytiq_client, other_docs)
    total_room = cfg.kept_total_page_limit - sum(other_pages.get(d, 1) for d in other_docs)
    docs = [d for d in await _tag_docs(analytiq_client, team_id, tag_id) if not _not_ready(d)]
    ids = [str(d["_id"]) for d in docs]
    rows = await _rows(analytiq_client, ids)
    with_ocr = await _has_ocr(analytiq_client, ids)
    room = page_limit
    out = {
        "page_limit": page_limit,
        "total_page_limit": cfg.kept_total_page_limit,
        "documents": 0,
        "pages": 0,
        "pinned_documents": 0,
        "pinned_pages": 0,
        "waiting_documents": 0,
        "waiting_pages": 0,
        "too_large_documents": 0,
        "ocr_documents": 0,
        "ocr_pages": 0,
        "auto_ocr_pages": cfg.auto_ocr_pages,
    }
    import analytiq_data as ad

    for doc in docs:
        doc_id = str(doc["_id"])
        pages = _pages(doc)
        out["documents"] += 1
        out["pages"] += pages
        cost = 0 if doc_id in other_docs else pages
        if pages <= room and cost <= total_room:
            room -= pages
            total_room -= cost
            out["pinned_documents"] += 1
            out["pinned_pages"] += pages
            needs_ocr = (
                doc_id not in with_ocr
                and (rows.get(doc_id) or {}).get("completed_at") is None
                and ad.common.doc.ocr_supported(doc.get("user_file_name", ""))
            )
            if needs_ocr:
                out["ocr_documents"] += 1
                out["ocr_pages"] += pages
                if ocr_seen is not None:
                    ocr_seen[doc_id] = pages
        else:
            out["waiting_documents"] += 1
            out["waiting_pages"] += pages
            if pages > page_limit:
                out["too_large_documents"] += 1
    out["confirmation_required"] = out["ocr_pages"] > cfg.auto_ocr_pages
    return out


async def validate_kept_tags(analytiq_client, team_id: str, kept_tags: list[KeptTag]) -> list[str]:
    """The kept tags that are not tags of the team."""
    ids = [ObjectId(k.tag_id) for k in kept_tags]
    found = {str(t["_id"]) async for t in _db(analytiq_client).tags.find({"team_id": team_id, "_id": {"$in": ids}}, {"_id": 1})}
    return [k.tag_id for k in kept_tags if k.tag_id not in found]
