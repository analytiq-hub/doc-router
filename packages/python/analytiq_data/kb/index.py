"""``get_chunks``: a document's passages, for every use (the knowledge base plan; delta's ``app/kb.py``).

A document is chunked and embedded once per team, whatever searches use it. Its index is its
``kb_docs`` row (the claim and the status) and its passages in ``kb_chunks_<team_id>``. ``get_chunks``
returns them, making them when they are not **current**:

* **current** means made from the document's present OCR result (``kb_docs.ocr_version``, the OCR
  blob's id), with the team's present chunking settings (``chunk_config``, a hash) and embedded with
  its present model. A forced OCR run, or a change of the settings, makes them stale, never wrong:
  they stay in use until the next ``get_chunks`` replaces them;
* **someone else is making them**: the caller waits for that run. The row is claimed as ``running``
  with a heartbeat in ``updated_at``; one silent for ``STALE_RUN`` (its process died) is taken over;
* **otherwise** it claims the row, reads the OCR pages (running OCR when there is none), cuts them
  into passages, reuses the embedding of identical text already in the team, embeds the rest, and
  **swaps** the old passages for the new in one transaction: a reader sees all the old or all the
  new. When only the embedding model changed, the passages stay and only their embeddings are made.

A document with no text, even after OCR, ends ``skipped`` (no passages). A failed run marks the row
``failed`` with the error and raises; the previous passages stay readable.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

import analytiq_data as ad
from analytiq_data.kb_search_index_ensure import ensure_team_kb_search_indexes
from analytiq_data.kb_search_indexes import kb_chunks_collection

from .chunking import Chunk, chunk_pages
from .config import KbConfig, merge_kb_config
from .embeddings import embed
from .models import EMBEDDING_MODELS

logger = logging.getLogger(__name__)

KB_INDEX_QUEUE = "kb_index"
HEARTBEAT_SECS = 30.0
STALE_RUN = timedelta(minutes=5)
WAIT_LIMIT = timedelta(minutes=30)
WAIT_STEP_SECS = 1.0
OCR_BUCKET = "ocr"
TABULAR = {".csv", ".xls", ".xlsx"}
PLAIN_TEXT = {".txt", ".md"}


class KbDocumentGone(Exception):
    """The document was deleted."""


@dataclass(frozen=True)
class StoredChunk:
    index: int
    text: str
    token_count: int
    page_start: int
    page_end: int
    heading_path: str | None
    chunk_type: str


def _db(analytiq_client):
    return analytiq_client.mongodb_async[analytiq_client.env]


def chunks_of(analytiq_client, team_id: str):
    return _db(analytiq_client)[kb_chunks_collection(team_id)]


def _now() -> datetime:
    return datetime.now(UTC)


async def team_kb_config(analytiq_client, team_id: str) -> KbConfig:
    team = await _db(analytiq_client).teams.find_one({"_id": ObjectId(team_id)}, {"kb_config": 1})
    return merge_kb_config((team or {}).get("kb_config"))


# Bump when the Markdown made from an OCR result changes (``_ocr_markdown_pages``): passages made
# from the earlier text are then no longer current, and the next index of each makes them again.
# 2: Textract tables without the padding to column width.
TEXT_VERSION = 2


def chunk_config_hash(cfg: KbConfig) -> str:
    """What the passages depend on in the settings: the chunker, its size and overlap, and the
    text preparation (not the embedding model, which has its own field); and ``TEXT_VERSION``."""
    chunker, size, overlap = cfg.chunking.effective()
    document = {"chunker": chunker, "size": size, "overlap": overlap, "preprocess": cfg.chunking.preprocess.model_dump()}
    if TEXT_VERSION > 1:
        document["text_version"] = TEXT_VERSION
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()[:16]


def needs_index(row: dict | None) -> bool:
    """No index to speak of and none on its way: what a preparation or a kept tag queues."""
    return not row or (row.get("completed_at") is None and row.get("status") not in ("queued", "running"))


# -- queueing -------------------------------------------------------------------------------------


async def queue_index(analytiq_client, team_id: str, doc_ids: list[str], *, force: bool = False) -> None:
    """Mark the documents' index ``queued`` (a run under way stays ``running``) and queue the
    ``kb_index`` jobs. ``force`` makes the passages again."""
    if not doc_ids:
        return
    db = _db(analytiq_client)
    now = _now()
    for doc_id in doc_ids:
        try:
            await db.kb_docs.update_one(
                {"_id": doc_id, "status": {"$ne": "running"}},
                {"$set": {"team_id": team_id, "status": "queued", "status_detail": None, "error": None, "updated_at": now}},
                upsert=True,
            )
        except DuplicateKeyError:
            pass  # running: the run under way will make the index
        await ad.queue.send_msg(analytiq_client, KB_INDEX_QUEUE, msg={"document_id": doc_id, "force": force})


async def reindex_stale(analytiq_client, team_id: str, cfg: KbConfig) -> int:
    """Queue the documents indexed with other settings than the team's now (another model or
    chunking): their passages stay in use until each job replaces them. Returns how many."""
    ids = [
        row["_id"]
        async for row in _db(analytiq_client).kb_docs.find(
            {
                "team_id": team_id,
                "completed_at": {"$ne": None},
                "chunk_count": {"$gt": 0},
                "status": {"$nin": ["evicted", "running"]},
                "$or": [{"chunk_config": {"$ne": chunk_config_hash(cfg)}}, {"model": {"$ne": cfg.embedding_model}}],
            },
            {"_id": 1},
        )
    ]
    await queue_index(analytiq_client, team_id, ids)
    return len(ids)


# -- reading --------------------------------------------------------------------------------------


async def read_chunks(analytiq_client, team_id: str, doc_id: str, *, skip: int = 0, limit: int = 0) -> list[StoredChunk]:
    """The document's passages in order (``skip`` and ``limit`` page them; 0 is no limit)."""
    rows = (
        chunks_of(analytiq_client, team_id)
        .find({"document_id": doc_id}, {"embedding": 0})
        .sort("chunk_index", 1)
        .skip(skip)
        .limit(limit)
    )
    return [
        StoredChunk(
            index=r["chunk_index"],
            text=r["chunk_text"],
            token_count=r.get("token_count", 0),
            page_start=r.get("page_start", 1),
            page_end=r.get("page_end", 1),
            heading_path=r.get("heading_path"),
            chunk_type=r.get("chunk_type", "prose"),
        )
        async for r in rows
    ]


async def ocr_version(analytiq_client, doc: dict) -> str | None:
    """The present OCR result's id (a new OCR run saves a new one), or for a file that needs no OCR
    the file's; None when there is none yet."""
    doc_id = str(doc["_id"])
    if not ad.common.doc.ocr_supported(doc.get("user_file_name", "")):
        return f"file:{doc.get('mongo_file_name')}"
    db = _db(analytiq_client)
    for key in (f"{doc_id}_json", f"{doc_id}_list"):
        # In the blob store: its content (a new OCR result with other text is another version).
        row = await ad.blobstore.find_blob(db, OCR_BUCKET, key)
        if row:
            return f"sha256:{row['sha256']}"
        # Not yet moved out of GridFS: the GridFS file's id, as before.
        found = await db[f"{OCR_BUCKET}.files"].find_one({"filename": key}, {"_id": 1})
        if found:
            return str(found["_id"])
    return None


def passages_current(row: dict | None, cfg: KbConfig, current_ocr: str | None) -> bool:
    """The stored passages were made from the present OCR with the present chunking settings and
    embedding model."""
    return bool(
        row
        and row.get("completed_at") is not None
        and current_ocr is not None
        and row.get("ocr_version") == current_ocr
        and row.get("chunk_config") == chunk_config_hash(cfg)
        and (row.get("chunk_count") == 0 or row.get("model") == cfg.embedding_model)
    )


async def _claim(analytiq_client, team_id: str, doc_id: str) -> bool:
    """Claim the document's index run: False when a live run of someone else holds it."""
    now = _now()
    try:
        await _db(analytiq_client).kb_docs.update_one(
            {"_id": doc_id, "$or": [{"status": {"$ne": "running"}}, {"updated_at": {"$lt": now - STALE_RUN}}]},
            {"$set": {"team_id": team_id, "status": "running", "status_detail": None, "error": None, "updated_at": now}},
            upsert=True,
        )
        return True
    except DuplicateKeyError:
        return False


async def _set_status(analytiq_client, doc_id: str, status: str, error: str | None = None, *, only_if: str | None = None) -> None:
    query: dict[str, Any] = {"_id": doc_id}
    if only_if:
        query["status"] = only_if
    await _db(analytiq_client).kb_docs.update_one(query, {"$set": {"status": status, "error": error, "updated_at": _now()}})


# -- the entry point ------------------------------------------------------------------------------


async def get_chunks(analytiq_client, team_id: str, doc_id: str, *, force: bool = False) -> list[StoredChunk]:
    """The document's passages, made when they are not current; ``force`` makes them again."""
    db = _db(analytiq_client)
    cfg = await team_kb_config(analytiq_client, team_id)
    config_hash = chunk_config_hash(cfg)
    deadline = time.monotonic() + WAIT_LIMIT.total_seconds()
    while True:
        doc = await db.docs.find_one({"_id": ObjectId(doc_id), "team_id": team_id})
        if doc is None:
            raise KbDocumentGone(f"Document {doc_id} was deleted")
        row = await db.kb_docs.find_one({"_id": doc_id})
        current_ocr = await ocr_version(analytiq_client, doc)
        if passages_current(row, cfg, current_ocr) and not force:
            if row.get("status") in ("queued", "failed"):  # what it was queued for is there
                await _set_status(analytiq_client, doc_id, "skipped" if row.get("chunk_count") == 0 else "completed")
            return await read_chunks(analytiq_client, team_id, doc_id)
        stale = row and row.get("status") == "running" and row.get("updated_at") and _aware(row["updated_at"]) < _now() - STALE_RUN
        busy = row and row.get("status") == "running" and not stale
        if not busy and await _claim(analytiq_client, team_id, doc_id):
            return await _run(analytiq_client, team_id, doc, cfg, config_hash, row or {}, force)
        force = False  # the run under way is the new one
        if time.monotonic() > deadline:
            raise TimeoutError("The document's index is still being made; try again later")
        await asyncio.sleep(WAIT_STEP_SECS)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _heartbeat(analytiq_client, doc_id: str) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECS)
        try:
            await _db(analytiq_client).kb_docs.update_one({"_id": doc_id, "status": "running"}, {"$set": {"updated_at": _now()}})
        except Exception as e:
            logger.warning(f"{doc_id}: could not write the index heartbeat: {e}")


async def _release(analytiq_client, doc_id: str, status: str, error: str | None) -> None:
    try:
        await _set_status(analytiq_client, doc_id, status, error, only_if="running")
    except Exception as e:  # the run's own error matters more
        logger.warning(f"{doc_id}: could not record the index run's end: {e}")


async def _run(analytiq_client, team_id: str, doc: dict, cfg: KbConfig, config_hash: str, row: dict, force: bool) -> list[StoredChunk]:
    """Make the index (the row is claimed); on failure mark the row and raise."""
    doc_id = str(doc["_id"])
    log_prefix = f"{team_id}/{doc_id}"
    heartbeat = asyncio.create_task(_heartbeat(analytiq_client, doc_id))
    try:
        model = EMBEDDING_MODELS[cfg.embedding_model]
        await ensure_team_kb_search_indexes(_db(analytiq_client), team_id, model.width)
        version, pages = await get_ocr_pages(analytiq_client, doc)
        passages_stay = (
            not force
            and row.get("chunk_count")
            and row.get("completed_at") is not None
            and row.get("ocr_version") == version
            and row.get("chunk_config") == config_hash
        )
        if passages_stay:  # only the embedding model changed
            await _embed_stored(analytiq_client, team_id, doc_id, cfg)
        else:
            chunks = await asyncio.to_thread(chunk_pages, pages, cfg.chunking)
            await _swap(analytiq_client, team_id, doc_id, chunks, cfg, config_hash, version)
        result = await read_chunks(analytiq_client, team_id, doc_id)
        # The settings changed while this run worked (``reindex_stale`` skips a running index): its
        # passages are kept until the next run, queued now, replaces them.
        now = await team_kb_config(analytiq_client, team_id)
        if chunk_config_hash(now) != config_hash or now.embedding_model != cfg.embedding_model:
            logger.info(f"{log_prefix}: the settings changed during the run; queued again")
            await queue_index(analytiq_client, team_id, [doc_id])
    except asyncio.CancelledError:
        await asyncio.shield(_release(analytiq_client, doc_id, "queued", None))
        raise
    except BaseException as e:
        await _release(analytiq_client, doc_id, "failed", str(e)[:2000] or type(e).__name__)
        raise
    finally:
        heartbeat.cancel()
    logger.info(f"{log_prefix}: indexed, {len(result)} passage(s)")
    return result


# -- OCR pages ------------------------------------------------------------------------------------


async def get_ocr_pages(analytiq_client, doc: dict) -> tuple[str, list[str]]:
    """The document's text as pages of Markdown, and the version they come from. OCR runs now
    when the document needs it and has none (as delta's ``get_ocr``)."""
    doc_id = str(doc["_id"])
    file_name = doc.get("user_file_name", "")
    if not ad.common.doc.ocr_supported(file_name):
        return f"file:{doc.get('mongo_file_name')}", await _file_pages(analytiq_client, doc)
    ocr_json = await ad.ocr.get_ocr_json(analytiq_client, doc_id)
    if ocr_json is None:
        ocr_json = await _run_ocr(analytiq_client, doc)
    version = await ocr_version(analytiq_client, doc)
    pages = await asyncio.to_thread(_ocr_markdown_pages, ocr_json, doc_id)
    if pages:
        await set_page_count(analytiq_client, doc_id, len(pages))
    return version or "", pages


async def _run_ocr(analytiq_client, doc: dict):
    """Run OCR on the document as the ``ocr`` job does, and save its result and text."""
    doc_id = str(doc["_id"])
    team_id = doc.get("team_id")
    pdf_file_name = doc.get("pdf_file_name")
    if not pdf_file_name:
        raise RuntimeError("The document has no PDF to read yet")
    file = await ad.common.get_file_async(analytiq_client, pdf_file_name)
    if not file or not file.get("blob"):
        raise RuntimeError("The document's PDF was not found")
    await ad.common.doc.update_doc_state(analytiq_client, doc_id, ad.common.doc.DOCUMENT_STATE_OCR_PROCESSING)
    ocr_cfg = await ad.ocr.fetch_team_ocr_config(analytiq_client, team_id)
    ocr_json = await ad.ocr.run_document_ocr(
        analytiq_client, file["blob"], team_id=team_id, document_id=doc_id, cfg=ocr_cfg,
        pdf_location=await ad.blobstore.native_location(analytiq_client, "files", pdf_file_name),
    )
    await ad.ocr.save_ocr_json(analytiq_client, doc_id, ocr_json, metadata=ad.ocr.ocr_blob_metadata(ocr_cfg), team_id=team_id)
    await ad.ocr.save_ocr_text_from_json(
        analytiq_client, doc_id, ocr_json, force=True, team_id=team_id, ocr_type=ocr_cfg.mode, ocr_cfg=ocr_cfg
    )
    await ad.common.doc.update_doc_state(analytiq_client, doc_id, ad.common.doc.DOCUMENT_STATE_OCR_COMPLETED)
    logger.info(f"{team_id}/{doc_id}: OCR run for the knowledge base")
    return ocr_json


_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_SEPARATOR_CELL = re.compile(r"^:?-+:?$")


def compact_markdown_tables(text: str) -> str:
    """Markdown tables without the padding to column width that textractor writes (a row of a wide
    table can be thousands of spaces long): each cell trimmed, a separator cell ``---`` (keeping its
    alignment colons). Delta writes its tables this way; the rows then fit a passage under their header."""

    def row(line: str) -> str:
        cells = [c.strip() for c in _CELL_SPLIT.split(line.strip())[1:-1]]
        if cells and all(_SEPARATOR_CELL.match(c) for c in cells):
            cells = [(":" if c.startswith(":") else "") + "---" + (":" if c.endswith(":") and len(c) > 1 else "") for c in cells]
        return "| " + " | ".join(cells) + " |"

    return "\n".join(row(line) if _TABLE_ROW.match(line) else line for line in text.split("\n"))


def _ocr_markdown_pages(ocr_json: Any, doc_id: str) -> list[str]:
    """The OCR result as Markdown pages: a Mistral or LLM result's own pages, Textract's through
    textractor (tables as Markdown, compacted); the plain text pages when neither works."""
    if ad.ocr.is_pages_markdown_ocr(ocr_json):
        pages = sorted(ocr_json.get("pages") or [], key=lambda p: p.get("index", 0))
        return [compact_markdown_tables(p.get("markdown") or "") for p in pages]
    try:
        from textractor.data.markdown_linearization_config import MarkdownLinearizationConfig

        textract_doc = ad.aws.textract.open_textract_document_from_ocr_json(ocr_json, document_id=doc_id)
        config = MarkdownLinearizationConfig(table_linearization_format="markdown")
        pages = [compact_markdown_tables(page.to_markdown(config=config)) for page in (textract_doc.pages or [])]
        if pages:
            return pages
    except Exception as e:
        logger.warning(f"{doc_id}: Textract markdown failed ({e}); using the plain OCR text")
    return ad.ocr.ocr_pages_plain_text_list(ocr_json) if isinstance(ocr_json, dict) else []


async def _file_pages(analytiq_client, doc: dict) -> list[str]:
    """A file that needs no OCR, as one page: text as it is, a spreadsheet as Markdown tables."""
    ext = os.path.splitext(doc.get("user_file_name", ""))[1].lower()
    if ext not in PLAIN_TEXT | TABULAR:
        return []
    original = await ad.common.get_file_async(analytiq_client, doc["mongo_file_name"])
    if not original or not original.get("blob"):
        return []
    blob = original["blob"]
    if ext in PLAIN_TEXT:
        try:
            return [blob.decode("utf-8")]
        except UnicodeDecodeError:
            return [blob.decode("latin-1")]
    table = await asyncio.to_thread(_tabular_markdown, ext, blob, str(doc["_id"]))
    return [table] if table else []


def _tabular_markdown(ext: str, blob: bytes, doc_id: str) -> str | None:
    """A CSV, XLS or XLSX file as Markdown tables (one per sheet, under its name)."""
    import pandas as pd

    try:
        if ext == ".csv":
            sheets = {"Sheet1": pd.read_csv(io.BytesIO(blob))}
        else:
            sheets = pd.read_excel(io.BytesIO(blob), sheet_name=None, engine="openpyxl" if ext == ".xlsx" else None)
    except Exception as e:
        logger.warning(f"{doc_id}: cannot read {ext}: {e}")
        return None
    parts: list[str] = []
    for name, frame in sheets.items():
        frame = frame.dropna(how="all", axis=0).dropna(how="all", axis=1)
        if frame.empty:
            continue
        if len(sheets) > 1:
            parts.append(f"## {name}\n")
        try:
            parts.append(frame.to_markdown(index=False))
        except ImportError:
            parts.append(frame.to_csv(index=False))
        parts.append("\n\n")
    return "".join(parts).strip() or None


async def set_page_count(analytiq_client, doc_id: str, pages: int) -> None:
    """Record a document's page count, counted (from the PDF or the OCR)."""
    if pages > 0:
        await _db(analytiq_client).docs.update_one(
            {"_id": ObjectId(doc_id)}, {"$set": {"page_count": pages, "pages_counted": True}}
        )


# -- embeddings -----------------------------------------------------------------------------------


async def _embeddings_for(analytiq_client, team_id: str, model: str, inputs: dict[str, str]) -> dict[str, list[float]]:
    """The embedding of each text hash: reused from a passage of the team with the same text and
    model, else made."""
    if not inputs:
        return {}
    vectors: dict[str, list[float]] = {}
    async for r in chunks_of(analytiq_client, team_id).find(
        {"text_hash": {"$in": list(inputs)}, "model": model, "embedding": {"$exists": True}}, {"text_hash": 1, "embedding": 1}
    ):
        vectors.setdefault(r["text_hash"], r["embedding"])
    missing = [h for h in inputs if h not in vectors]
    if missing:
        made = await embed(analytiq_client, team_id, model, [inputs[h] for h in missing], kind="document")
        vectors.update(dict(zip(missing, made.vectors, strict=True)))
        logger.info(f"{team_id}: embedded {len(missing)} passage(s), reused {len(inputs) - len(missing)}")
    return vectors


def _hash(chunk: Chunk) -> str:
    return chunk.text_hash.hex()


async def _swap(analytiq_client, team_id: str, doc_id: str, chunks: list[Chunk], cfg: KbConfig, config_hash: str, version: str) -> None:
    """Replace the document's passages with these, embedded, in one transaction."""
    vectors = await _embeddings_for(analytiq_client, team_id, cfg.embedding_model, {_hash(c): c.embedding_input for c in chunks})
    db = _db(analytiq_client)
    collection = chunks_of(analytiq_client, team_id)
    now = _now()
    new = [
        {
            "document_id": doc_id,
            "chunk_index": c.index,
            "chunk_text": c.text,
            "token_count": c.token_count,
            "page_start": c.page_start,
            "page_end": c.page_end,
            "heading_path": c.heading_path or None,
            "chunk_type": c.chunk_type,
            "text_hash": _hash(c),
            "model": cfg.embedding_model,
            "embedding": vectors[_hash(c)],
            "indexed_at": now,
        }
        for c in chunks
    ]

    async def _txn(session):
        if await db.docs.count_documents({"_id": ObjectId(doc_id), "team_id": team_id}, session=session) == 0:
            raise KbDocumentGone(f"Document {doc_id} was deleted during its indexing")
        await collection.delete_many({"document_id": doc_id}, session=session)
        if new:
            await collection.insert_many(new, session=session)
        await db.kb_docs.update_one(
            {"_id": doc_id},
            {
                "$set": {
                    "team_id": team_id,
                    "status": "completed" if new else "skipped",
                    "status_detail": None if new else "The document has no text",
                    "error": None,
                    "ocr_version": version,
                    "chunk_config": config_hash,
                    "model": cfg.embedding_model,
                    "chunk_count": len(new),
                    "completed_at": now,
                    "updated_at": now,
                }
            },
            session=session,
        )

    async with await analytiq_client.mongodb_async.start_session() as session:
        await session.with_transaction(_txn)


async def _embed_stored(analytiq_client, team_id: str, doc_id: str, cfg: KbConfig) -> None:
    """Embed a document's stored passages with the team's present model (one model per team)."""
    collection = chunks_of(analytiq_client, team_id)
    rows = await collection.find({"document_id": doc_id}, {"chunk_text": 1, "heading_path": 1, "text_hash": 1}).to_list(None)
    inputs = {r["text_hash"]: f"{r['heading_path']}\n\n{r['chunk_text']}" if r.get("heading_path") else r["chunk_text"] for r in rows}
    vectors = await _embeddings_for(analytiq_client, team_id, cfg.embedding_model, inputs)
    for r in rows:
        await collection.update_one(
            {"_id": r["_id"]}, {"$set": {"model": cfg.embedding_model, "embedding": vectors[r["text_hash"]]}}
        )
    await _db(analytiq_client).kb_docs.update_one(
        {"_id": doc_id},
        {"$set": {"model": cfg.embedding_model, "status": "completed", "error": None, "completed_at": _now(), "updated_at": _now()}},
    )


async def remove_document(analytiq_client, team_id: str, doc_id: str) -> None:
    """Delete a document's index (the document is deleted)."""
    db = _db(analytiq_client)
    await chunks_of(analytiq_client, team_id).delete_many({"document_id": doc_id})
    await db.kb_docs.delete_one({"_id": doc_id})
    await db.kb_pins.delete_many({"document_id": doc_id})
