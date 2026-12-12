# knowledge_bases.py

# Standard library imports
import asyncio
import json
import logging
import hashlib
import time
from datetime import datetime, UTC
from typing import Optional, List, Dict, Literal, Any
from pydantic import BaseModel, Field, field_validator, model_validator

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException, Query, Body, BackgroundTasks
from bson import ObjectId

# Local imports
import analytiq_data as ad
from analytiq_data.common.kb_list import list_knowledge_base_docs_for_org
from analytiq_data.kb.chunking_config import (
    ChunkingPreprocessConfig,
    ChunkingPresetName,
    chunking_preprocess_for_preset,
    chunking_preprocess_from_kb_dict,
)
from analytiq_data.kb_search_indexes import (
    kb_lexical_search_index_definition,
    kb_vector_search_index_definition,
)
from app.org_auth import require_org_config_read, require_org_config_write, require_org_documents_read, require_org_documents_write, require_org_runs_execute
from app.models import User
from app.routes.agent import CreateThreadBody, CreateThreadResponse, ThreadDetail, ThreadSummary
from analytiq_data.payments.exceptions import SPUCreditException
from app.routes.llm import LLMMessage

# Configure logger
logger = logging.getLogger(__name__)

# Initialize FastAPI router
knowledge_bases_router = APIRouter(tags=["knowledge-bases"])

# KB Configuration Constants
VALID_CHUNKER_TYPES = ["token", "word", "sentence", "recursive"]
# Note: "semantic", "late", and "sdpm" are disabled as they require sentence_transformers (large dependency)
# "markdown" was removed: use chunker_type="recursive" + chef_type="markdown" in chunking_preprocess (Phase 1c).
DEFAULT_CHUNKER_TYPE = "recursive"  # prose chunker; chef_type="auto" in chunking_preprocess drives MarkdownChef
DEFAULT_CHUNK_SIZE = 512
DEFAULT_CHUNK_OVERLAP = 128
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_COALESCE_NEIGHBORS = 1
MIN_CHUNK_SIZE = 50
MAX_CHUNK_SIZE = 2000
MAX_COALESCE_NEIGHBORS = 5

# KB Models
class KnowledgeBaseConfig(BaseModel):
    name: str = Field(..., description="Human-readable name for the KB")
    description: str = Field(default="", description="Optional description")
    system_prompt: str = Field(
        default="",
        description="Optional system prompt prepended to prompts that use this KB",
    )
    tag_ids: List[str] = Field(default_factory=list, description="Tag IDs for auto-indexing")
    chunker_type: str = Field(default=DEFAULT_CHUNKER_TYPE, description="Chonkie chunker type")
    chunk_size: int = Field(default=DEFAULT_CHUNK_SIZE, description="Target tokens per chunk")
    chunk_overlap: int = Field(default=DEFAULT_CHUNK_OVERLAP, description="Overlap tokens between chunks")
    embedding_model: str = Field(default=DEFAULT_EMBEDDING_MODEL, description="LiteLLM embedding model")
    coalesce_neighbors: int = Field(default=DEFAULT_COALESCE_NEIGHBORS, description="Number of neighboring chunks to include (0-5)")
    reconcile_enabled: bool = Field(default=False, description="Enable periodic automatic reconciliation")
    reconcile_interval_seconds: Optional[int] = Field(default=None, ge=60, description="Reconciliation interval in seconds (minimum 60), required if reconcile_enabled=True")
    min_vector_score: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="For empty-query vector-only browse: drop chunks below this cosine similarity",
    )
    chunking_preset: Optional[ChunkingPresetName] = Field(
        default="structured_doc",
        description="Named preprocessing preset; user overrides via chunking_preprocess fields",
    )
    chunking_preprocess: ChunkingPreprocessConfig = Field(
        default_factory=lambda: chunking_preprocess_for_preset("structured_doc"),
        description="Pre-index text preprocessing and heading/embedding options",
    )

    @field_validator('chunker_type')
    @classmethod
    def validate_chunker_type(cls, v):
        if v not in VALID_CHUNKER_TYPES:
            raise ValueError(f"chunker_type must be one of {VALID_CHUNKER_TYPES}")
        return v

    @field_validator('chunk_size')
    @classmethod
    def validate_chunk_size(cls, v):
        if v < MIN_CHUNK_SIZE or v > MAX_CHUNK_SIZE:
            raise ValueError(f"chunk_size must be between {MIN_CHUNK_SIZE} and {MAX_CHUNK_SIZE}")
        return v
    
    @field_validator('chunk_overlap')
    @classmethod
    def validate_chunk_overlap(cls, v):
        if v < 0:
            raise ValueError("chunk_overlap must be non-negative")
        return v
    
    @model_validator(mode='after')
    def validate_chunk_overlap_vs_size(self):
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be less than chunk_size")
        return self
    
    @field_validator('coalesce_neighbors')
    @classmethod
    def validate_coalesce_neighbors(cls, v):
        if v < 0 or v > MAX_COALESCE_NEIGHBORS:
            raise ValueError(f"coalesce_neighbors must be between 0 and {MAX_COALESCE_NEIGHBORS}")
        return v
    
    @model_validator(mode='after')
    def validate_reconcile_config(self):
        # Only require interval if reconciliation is enabled
        if self.reconcile_enabled and self.reconcile_interval_seconds is None:
            raise ValueError("reconcile_interval_seconds is required when reconcile_enabled=True")
        # If reconciliation is disabled, allow interval to be saved (user can change it in UI)
        # The interval will be ignored by the worker, but saved for when they re-enable
        return self

class KnowledgeBaseUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    tag_ids: Optional[List[str]] = None
    coalesce_neighbors: Optional[int] = None
    reconcile_enabled: Optional[bool] = None
    reconcile_interval_seconds: Optional[int] = Field(default=None, ge=60, description="Reconciliation interval in seconds (minimum 60)")
    min_vector_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    chunking_preset: Optional[ChunkingPresetName] = None
    chunking_preprocess: Optional[ChunkingPreprocessConfig] = None
    chunker_type: Optional[str] = None
    chunk_size: Optional[int] = Field(default=None, ge=1)
    chunk_overlap: Optional[int] = Field(default=None, ge=0)

    @field_validator('chunker_type')
    @classmethod
    def validate_chunker_type(cls, v):
        if v is not None and v not in VALID_CHUNKER_TYPES:
            raise ValueError(f"chunker_type must be one of {VALID_CHUNKER_TYPES}")
        return v

    @field_validator('coalesce_neighbors')
    @classmethod
    def validate_coalesce_neighbors(cls, v):
        if v is not None and (v < 0 or v > MAX_COALESCE_NEIGHBORS):
            raise ValueError(f"coalesce_neighbors must be between 0 and {MAX_COALESCE_NEIGHBORS}")
        return v
    
    @model_validator(mode='after')
    def validate_reconcile_config(self):
        # Only require interval if reconciliation is enabled
        if self.reconcile_enabled is True and self.reconcile_interval_seconds is None:
            raise ValueError("reconcile_interval_seconds is required when reconcile_enabled=True")
        # If reconciliation is disabled, allow interval to be saved (user can change it in UI)
        # The interval will be ignored by the worker, but saved for when they re-enable
        return self

class KnowledgeBase(KnowledgeBaseConfig):
    kb_id: str
    embedding_dimensions: int
    status: Literal["indexing", "active", "error"]
    document_count: int
    chunk_count: int
    created_at: datetime
    updated_at: datetime
    last_reconciled_at: Optional[datetime] = None

class ListKnowledgeBasesResponse(BaseModel):
    knowledge_bases: List[KnowledgeBase]
    total_count: int

class KnowledgeBaseDocument(BaseModel):
    document_id: str
    document_name: str
    chunk_count: int
    indexed_at: datetime

class ListKBDocumentsResponse(BaseModel):
    documents: List[KnowledgeBaseDocument]
    total_count: int

class KBSearchRequest(BaseModel):
    query: str = Field(..., description="Search query text")
    top_k: int = Field(default=5, ge=1, le=20, description="Number of results to return")
    skip: int = Field(default=0, ge=0, description="Pagination offset")
    metadata_filter: Optional[Dict[str, Any]] = Field(default=None, description="Metadata filters (sanitized server-side)")
    upload_date_from: Optional[datetime] = Field(default=None, description="Filter by upload date from")
    upload_date_to: Optional[datetime] = Field(default=None, description="Filter by upload date to")
    coalesce_neighbors: Optional[int] = Field(default=None, ge=0, le=MAX_COALESCE_NEIGHBORS, description="Override KB default")

class KBSearchResult(BaseModel):
    content: str
    source: str
    document_id: str
    relevance: Optional[float] = Field(
        default=None,
        description="Fused relevance from $rankFusion when hybrid path is used; "
        "vector similarity score when vector-only fallback is used. Not comparable across modes.",
    )
    chunk_index: int
    is_matched: bool
    indexed_text_start: Optional[int] = Field(
        default=None,
        description="Start index in canonical indexed full text at chunking time, when stored on the vector",
    )
    indexed_text_end: Optional[int] = Field(
        default=None,
        description="End index (exclusive) in canonical indexed full text, when stored",
    )
    heading_path: Optional[str] = Field(default=None, description="Heading breadcrumb when stored on the vector")
    page_start: Optional[int] = Field(default=None, description="1-based page start when known")
    page_end: Optional[int] = Field(default=None, description="1-based page end when known")
    chunk_type: Optional[str] = Field(default=None, description='Chunk segment type when stored')

class KBSearchResponse(BaseModel):
    results: List[KBSearchResult]
    query: str
    total_count: int
    skip: int
    top_k: int

class KBChatRequest(BaseModel):
    model: str = Field(..., description="The LLM model to use (e.g., 'claude-haiku-5-5')")
    messages: List[LLMMessage] = Field(..., description="Array of messages for the conversation")
    temperature: Optional[float] = Field(default=0.7, description="Sampling temperature (0.0 to 2.0)")
    max_tokens: Optional[int] = Field(default=None, description="Maximum tokens to generate")
    stream: bool = Field(default=True, description="Whether to stream the response (SSE). If false, returns a single JSON object with text, tool_calls, and tool_results.")
    metadata_filter: Optional[Dict[str, Any]] = Field(default=None, description="Metadata filters (sanitized server-side)")
    upload_date_from: Optional[datetime] = Field(default=None, description="Filter by upload date from")
    upload_date_to: Optional[datetime] = Field(default=None, description="Filter by upload date to")
    thread_id: Optional[str] = Field(default=None, description="If set, persist this turn to the thread after success")
    truncate_thread_to_message_count: Optional[int] = Field(default=None, description="If set with thread_id, keep only this many messages before appending (resubmit-from-turn)")

class KBChunk(BaseModel):
    chunk_index: int
    chunk_text: str
    token_count: int
    indexed_at: datetime
    indexed_text_start: Optional[int] = Field(
        default=None,
        description="Start index in the canonical indexed full text used when chunking (UTF-8 characters)",
    )
    indexed_text_end: Optional[int] = Field(
        default=None,
        description="End index (exclusive) in the canonical indexed full text used when chunking",
    )
    heading_path: Optional[str] = Field(
        default=None,
        description="Nearest markdown heading breadcrumb at chunking time (embedding may include this prefix)",
    )
    page_start: Optional[int] = Field(default=None, description="1-based start page from OCR linearization when known")
    page_end: Optional[int] = Field(default=None, description="1-based end page when known")
    chunk_type: Optional[str] = Field(default=None, description='Segment type: "prose", "table", or "code"')

class ListKBChunksResponse(BaseModel):
    chunks: List[KBChunk]
    total_count: int

# Helper Functions
def _chunking_fields_from_kb_doc(kb: dict) -> tuple[Optional[ChunkingPresetName], ChunkingPreprocessConfig]:
    """MongoDB doc may omit chunking fields. API exposes only ``plain`` | ``structured_doc``."""
    cprep = chunking_preprocess_from_kb_dict(kb)
    preset_raw = kb.get("chunking_preset")
    preset_out: Optional[ChunkingPresetName] = None
    if preset_raw == "plain":
        preset_out = "plain"
    elif preset_raw == "structured_doc":
        preset_out = "structured_doc"
    return preset_out, cprep


async def detect_embedding_dimensions(embedding_model: str, analytiq_client) -> int:
    """
    Auto-detect embedding dimensions by making a test call to LiteLLM.
    
    Args:
        embedding_model: LiteLLM model string
        analytiq_client: AnalytiqClient instance
        
    Returns:
        Dimension count
        
    Raises:
        HTTPException: If embedding model is invalid or API call fails
    """
    try:
        response = await ad.llm.aembedding(analytiq_client, embedding_model, ["test"])

        if not response.data or len(response.data) == 0:
            raise HTTPException(status_code=400, detail="Invalid embedding model response")

        return len(response.data[0]["embedding"])

    except Exception as e:
        logger.error(f"Failed to detect embedding dimensions for {embedding_model}: {e}")
        raise HTTPException(
            status_code=400,
            detail=f"Failed to detect embedding dimensions: {str(e)}"
        )

async def wait_for_vector_index_ready(
    analytiq_client,
    kb_id: str,
    embedding_dimensions: int,
    max_wait_seconds: int = 60,
    poll_interval: float = 1.0,
) -> None:
    """
    Poll ``listSearchIndexes`` until the vector index is queryable.

    Call after ``createSearchIndexes`` so clients do not hit "no index in catalog" races.

    Args:
        analytiq_client: AnalytiqClient instance
        kb_id: Knowledge base ID
        embedding_dimensions: Embedding width for the KB (must match ``kb_vector_index``)
        max_wait_seconds: Maximum time to wait in seconds
        poll_interval: Time between polls in seconds

    Raises:
        HTTPException: 503 if the index does not become queryable in time; 500 on unexpected errors
    """
    db = ad.common.get_async_db(analytiq_client)
    collection_name = f"kb_vectors_{kb_id}"
    collection = db[collection_name]
    max_attempts = max(1, int(max_wait_seconds / poll_interval))

    last_status = "UNKNOWN"
    for i in range(max_attempts):
        try:
            cursor = collection.list_search_indexes(name="kb_vector_index")
            indexes = await cursor.to_list(length=10)
            if indexes:
                last_status = indexes[0].get("status", "UNKNOWN")
                queryable = indexes[0].get("queryable", False)
                if queryable:
                    logger.info(
                        f"Vector index for KB {kb_id} is queryable (status={last_status}) after {i * poll_interval:.1f}s"
                    )
                    return
                logger.debug(
                    f"Vector index for KB {kb_id} not ready: status={last_status} queryable={queryable} "
                    f"(attempt {i + 1}/{max_attempts})"
                )
            else:
                last_status = "NOT_FOUND"
                logger.debug(
                    f"Vector index for KB {kb_id} not yet visible (attempt {i + 1}/{max_attempts})"
                )
        except Exception as e:
            logger.warning(
                f"Error polling vector index status for KB {kb_id} (attempt {i + 1}/{max_attempts}): {e}"
            )

        if i < max_attempts - 1:
            await asyncio.sleep(poll_interval)

    raise HTTPException(
        status_code=503,
        detail=(
            f"Knowledge base search index not ready after {max_wait_seconds}s "
            f"(last status: {last_status}). "
            f"This may indicate the MongoDB cluster does not support Atlas Search / Vector Search."
        ),
    )

async def create_vector_search_index(
    analytiq_client,
    kb_id: str,
    embedding_dimensions: int,
    organization_id: str
) -> None:
    """
    Create MongoDB Search indexes on the KB vector collection: vector search (embeddings)
    and lexical Atlas Search on ``chunk_text`` for hybrid retrieval.

    Args:
        analytiq_client: AnalytiqClient instance
        kb_id: Knowledge base ID
        embedding_dimensions: Number of dimensions in the embedding vectors
        organization_id: Organization ID for filtering
        
    Raises:
        HTTPException: If index creation fails
    """
    db = ad.common.get_async_db(analytiq_client)
    collection_name = f"kb_vectors_{kb_id}"
    
    # Ensure the collection exists before creating the search index
    # MongoDB requires the collection to exist before creating a search index
    # We ensure it exists by inserting a temporary document (keep it until index is created)
    collection = db[collection_name]
    temp_doc_inserted = False
    try:
        # Insert a temporary document to ensure collection exists
        # Keep it until after index creation - mongot may need the collection to have content
        await collection.insert_one({"_id": "temp_init", "temp": True})
        temp_doc_inserted = True
        logger.info(f"Ensured collection {collection_name} exists for KB {kb_id}")
    except Exception as e:
        # If insert fails, collection might not exist - try creating it explicitly
        logger.warning(f"Could not ensure collection exists via insert, trying create_collection: {e}")
        try:
            await db.create_collection(collection_name)
            # After creating, insert temp doc to make it visible to mongot
            await collection.insert_one({"_id": "temp_init", "temp": True})
            temp_doc_inserted = True
            logger.info(f"Created collection {collection_name} for KB {kb_id}")
        except Exception as create_error:
            # Collection might already exist, that's okay - try inserting temp doc
            if "already exists" not in str(create_error).lower() and "NamespaceExists" not in str(create_error):
                logger.warning(f"Collection creation issue (may already exist): {create_error}")
            try:
                await collection.insert_one({"_id": "temp_init", "temp": True})
                temp_doc_inserted = True
            except Exception:
                pass  # Collection exists but we can't insert - proceed anyway
    
    # Atlas / MongoDB Search: vector + lexical indexes in one command
    search_indexes = [
        kb_vector_search_index_definition(embedding_dimensions),
        kb_lexical_search_index_definition(),
    ]

    # Create the search indexes - fail if this doesn't work
    try:
        # Use createSearchIndexes command (works for both Atlas and self-hosted 8.2+)
        t0 = time.monotonic()
        await db.command({
            "createSearchIndexes": collection_name,
            "indexes": search_indexes
        })
        logger.info(
            f"Created vector + lexical search indexes for KB {kb_id} "
            f"(kb_vector_index, kb_lexical_index)"
        )

        # Clean up temporary document after successful index creation
        if temp_doc_inserted:
            try:
                await collection.delete_one({"_id": "temp_init"})
            except Exception:
                pass  # Ignore cleanup errors

        t0 = time.monotonic()
        await wait_for_vector_index_ready(
            analytiq_client,
            kb_id=kb_id,
            embedding_dimensions=embedding_dimensions,
        )
        logger.info(
            f"Vector index for KB {kb_id} became queryable in {time.monotonic() - t0:.1f}s"
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to create KB search indexes for KB {kb_id}: {e}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to create KB search indexes: {str(e)}. "
            f"Ensure MongoDB supports Vector Search and Atlas Search (Atlas or 8.2+ with mongot)."
        )

async def validate_tag_ids(tag_ids: List[str], organization_id: str, analytiq_client) -> None:
    """
    Validate that all tag IDs exist and belong to the organization.
    
    Args:
        tag_ids: List of tag IDs to validate
        organization_id: Organization ID
        analytiq_client: AnalytiqClient instance
        
    Raises:
        HTTPException: If any tag ID is invalid
    """
    if not tag_ids:
        return
    
    db = ad.common.get_async_db(analytiq_client)
    
    # Convert to ObjectIds for query
    tag_object_ids = []
    for tag_id in tag_ids:
        try:
            tag_object_ids.append(ObjectId(tag_id))
        except Exception:
            raise HTTPException(status_code=400, detail=f"Invalid tag ID format: {tag_id}")
    
    # Check all tags exist and belong to org
    tags = await db.tags.find({
        "_id": {"$in": tag_object_ids},
        "organization_id": organization_id
    }).to_list(None)
    
    found_tag_ids = {str(tag["_id"]) for tag in tags}
    missing_tags = set(tag_ids) - found_tag_ids
    
    if missing_tags:
        raise HTTPException(
            status_code=400,
            detail=f"Tags not found or not accessible: {list(missing_tags)}"
        )


async def _finalize_knowledge_base_creation(
    organization_id: str,
    kb_id: str,
    embedding_dimensions: int,
) -> None:
    """
    Build MongoDB search indexes, mark KB active, then reconcile matching documents.
    Runs after the create HTTP response (BackgroundTasks / ASGI); clients should poll GET until status is active or error.
    """
    try:
        analytiq_client = ad.common.get_analytiq_client()
        db = ad.common.get_async_db(analytiq_client)
        doc = await db.knowledge_bases.find_one(
            {"_id": ObjectId(kb_id), "organization_id": organization_id}
        )
        if not doc:
            logger.info(f"KB finalize skipped: {kb_id} not found")
            return
        if doc.get("status") != "indexing":
            logger.info(
                f"KB finalize skipped: {kb_id} status={doc.get('status')} (expected indexing)"
            )
            return

        await create_vector_search_index(
            analytiq_client,
            kb_id,
            embedding_dimensions,
            organization_id,
        )
        await db.knowledge_bases.update_one(
            {"_id": ObjectId(kb_id)},
            {"$set": {"status": "active", "updated_at": datetime.now(UTC)}},
        )
    except Exception as e:
        logger.exception(f"KB {kb_id} search index setup failed: {e}")
        try:
            analytiq_client = ad.common.get_analytiq_client()
            db = ad.common.get_async_db(analytiq_client)
            await db.knowledge_bases.update_one(
                {"_id": ObjectId(kb_id), "organization_id": organization_id},
                {"$set": {"status": "error", "updated_at": datetime.now(UTC)}},
            )
        except Exception:
            logger.exception(f"Failed to mark KB {kb_id} as error")
        try:
            db = ad.common.get_async_db(ad.common.get_analytiq_client())
            await db[f"kb_vectors_{kb_id}"].drop()
        except Exception:
            pass
        return

    try:
        analytiq_client = ad.common.get_analytiq_client()
        await ad.kb.reconciliation.reconcile_knowledge_base(
            analytiq_client=analytiq_client,
            organization_id=organization_id,
            kb_id=kb_id,
            dry_run=False,
        )
        logger.info(f"Reconciliation finished for newly created KB {kb_id}")
    except Exception as e:
        logger.error(f"Error reconciling newly created KB {kb_id}: {e}")


# API Endpoints
@knowledge_bases_router.post("/v0/orgs/{organization_id}/knowledge-bases", response_model=KnowledgeBase)
async def create_knowledge_base(
    organization_id: str,
    background_tasks: BackgroundTasks,
    config: KnowledgeBaseConfig = Body(...),
    current_user: User = Depends(require_org_config_write)
):
    """Create a new knowledge base (returns immediately with status indexing; poll GET until active or error)."""
    logger.info(f"Creating KB for org {organization_id}: {config.name}")
    
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    
    # Validate tag IDs
    await validate_tag_ids(config.tag_ids, organization_id, analytiq_client)
    
    # Auto-detect embedding dimensions
    embedding_dimensions = await detect_embedding_dimensions(config.embedding_model, analytiq_client)
    
    # Create KB document
    now = datetime.now(UTC)
    kb_doc = {
        "organization_id": organization_id,
        "name": config.name,
        "description": config.description,
        "system_prompt": config.system_prompt,
        "tag_ids": config.tag_ids,
        "chunker_type": config.chunker_type,
        "chunk_size": config.chunk_size,
        "chunk_overlap": config.chunk_overlap,
        "embedding_model": config.embedding_model,
        "embedding_dimensions": embedding_dimensions,
        "coalesce_neighbors": config.coalesce_neighbors,
        "reconcile_enabled": config.reconcile_enabled,
        "reconcile_interval_seconds": config.reconcile_interval_seconds,
        "min_vector_score": config.min_vector_score,
        "chunking_preset": config.chunking_preset,
        "chunking_preprocess": config.chunking_preprocess.model_dump(),
        "last_reconciled_at": None,
        "status": "indexing",  # Will be set to "active" after index creation
        "document_count": 0,
        "chunk_count": 0,
        "created_at": now,
        "updated_at": now
    }

    result = await db.knowledge_bases.insert_one(kb_doc)
    kb_id = str(result.inserted_id)

    background_tasks.add_task(
        _finalize_knowledge_base_creation,
        organization_id,
        kb_id,
        embedding_dimensions,
    )

    # Fetch and return created KB (still indexing until background task completes)
    kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id)})
    
    # Normalize timestamps to UTC-aware if they're naive
    created_at = kb["created_at"]
    if isinstance(created_at, datetime) and created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    
    updated_at = kb["updated_at"]
    if isinstance(updated_at, datetime) and updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    
    last_reconciled_at = kb.get("last_reconciled_at")
    if last_reconciled_at and isinstance(last_reconciled_at, datetime) and last_reconciled_at.tzinfo is None:
        last_reconciled_at = last_reconciled_at.replace(tzinfo=UTC)
    
    kb_dict = config.model_dump()
    kb_dict["kb_id"] = kb_id
    kb_dict["embedding_dimensions"] = kb["embedding_dimensions"]
    kb_dict["status"] = kb["status"]
    kb_dict["document_count"] = kb["document_count"]
    kb_dict["chunk_count"] = kb["chunk_count"]
    kb_dict["created_at"] = created_at
    kb_dict["updated_at"] = updated_at
    kb_dict["last_reconciled_at"] = last_reconciled_at
    return KnowledgeBase(**kb_dict)

@knowledge_bases_router.get("/v0/orgs/{organization_id}/knowledge-bases", response_model=ListKnowledgeBasesResponse)
async def list_knowledge_bases(
    organization_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    name_search: Optional[str] = Query(None),
    sort: Optional[str] = Query(None, description="JSON-encoded MUI DataGrid sortModel (array)."),
    filters: Optional[str] = Query(None, description="JSON-encoded MUI DataGrid filterModel (object)."),
    current_user: User = Depends(require_org_config_read)
):
    """List knowledge bases for an organization"""
    sort_model = None
    filter_model = None
    if sort:
        try:
            sort_model = json.loads(sort)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid sort JSON")
    if filters:
        try:
            filter_model = json.loads(filters)
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid filters JSON")

    logger.info(
        f"list_knowledge_bases(): org={organization_id} skip={skip} limit={limit} "
        f"name_search={name_search} sort_model={sort_model} filter_model={filter_model}"
    )
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)

    kbs, total_count = await list_knowledge_base_docs_for_org(
        db,
        organization_id,
        skip=skip,
        limit=limit,
        name_search=name_search,
        sort_model=sort_model,
        filter_model=filter_model,
    )
    
    knowledge_bases = []
    for kb in kbs:
        # Normalize timestamps to UTC-aware if they're naive
        created_at = kb["created_at"]
        if isinstance(created_at, datetime) and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        
        updated_at = kb["updated_at"]
        if isinstance(updated_at, datetime) and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        
        last_reconciled_at = kb.get("last_reconciled_at")
        if last_reconciled_at and isinstance(last_reconciled_at, datetime) and last_reconciled_at.tzinfo is None:
            last_reconciled_at = last_reconciled_at.replace(tzinfo=UTC)
        
        cpreset, cprep = _chunking_fields_from_kb_doc(kb)
        knowledge_bases.append(KnowledgeBase(
            kb_id=str(kb["_id"]),
            embedding_dimensions=kb["embedding_dimensions"],
            status=kb["status"],
            document_count=kb["document_count"],
            chunk_count=kb["chunk_count"],
            created_at=created_at,
            updated_at=updated_at,
            name=kb["name"],
            description=kb.get("description", ""),
            tag_ids=kb.get("tag_ids", []),
            chunker_type=kb["chunker_type"],
            chunk_size=kb["chunk_size"],
            chunk_overlap=kb["chunk_overlap"],
            embedding_model=kb["embedding_model"],
            coalesce_neighbors=kb.get("coalesce_neighbors", DEFAULT_COALESCE_NEIGHBORS),
            reconcile_enabled=kb.get("reconcile_enabled", False),
            reconcile_interval_seconds=kb.get("reconcile_interval_seconds"),
            last_reconciled_at=last_reconciled_at,
            system_prompt=kb.get("system_prompt", ""),
            min_vector_score=kb.get("min_vector_score"),
            chunking_preset=cpreset,
            chunking_preprocess=cprep,
        ))
    
    return ListKnowledgeBasesResponse(
        knowledge_bases=knowledge_bases,
        total_count=total_count
    )

@knowledge_bases_router.get("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}", response_model=KnowledgeBase)
async def get_knowledge_base(
    organization_id: str,
    kb_id: str,
    current_user: User = Depends(require_org_config_read)
):
    """Get a knowledge base by ID"""
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    
    kb = await db.knowledge_bases.find_one({
        "_id": ObjectId(kb_id),
        "organization_id": organization_id
    })
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    # Normalize timestamps to UTC-aware if they're naive
    created_at = kb["created_at"]
    if isinstance(created_at, datetime) and created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    
    updated_at = kb["updated_at"]
    if isinstance(updated_at, datetime) and updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    
    last_reconciled_at = kb.get("last_reconciled_at")
    if last_reconciled_at and isinstance(last_reconciled_at, datetime) and last_reconciled_at.tzinfo is None:
        last_reconciled_at = last_reconciled_at.replace(tzinfo=UTC)
    
    cpreset, cprep = _chunking_fields_from_kb_doc(kb)
    return KnowledgeBase(
        kb_id=kb_id,
        embedding_dimensions=kb["embedding_dimensions"],
        status=kb["status"],
        document_count=kb["document_count"],
        chunk_count=kb["chunk_count"],
        created_at=created_at,
        updated_at=updated_at,
        name=kb["name"],
        description=kb.get("description", ""),
        tag_ids=kb.get("tag_ids", []),
        chunker_type=kb["chunker_type"],
        chunk_size=kb["chunk_size"],
        chunk_overlap=kb["chunk_overlap"],
        embedding_model=kb["embedding_model"],
        coalesce_neighbors=kb.get("coalesce_neighbors", DEFAULT_COALESCE_NEIGHBORS),
        reconcile_enabled=kb.get("reconcile_enabled", False),
        reconcile_interval_seconds=kb.get("reconcile_interval_seconds"),
        last_reconciled_at=last_reconciled_at,
        system_prompt=kb.get("system_prompt", ""),
        min_vector_score=kb.get("min_vector_score"),
        chunking_preset=cpreset,
        chunking_preprocess=cprep,
    )

@knowledge_bases_router.put("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}", response_model=KnowledgeBase)
async def update_knowledge_base(
    organization_id: str,
    kb_id: str,
    update: KnowledgeBaseUpdate = Body(...),
    current_user: User = Depends(require_org_config_write)
):
    """Update a knowledge base (only mutable fields)"""
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    
    # Verify KB exists and belongs to org
    kb = await db.knowledge_bases.find_one({
        "_id": ObjectId(kb_id),
        "organization_id": organization_id
    })
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    # Validate tag IDs if provided
    if update.tag_ids is not None:
        await validate_tag_ids(update.tag_ids, organization_id, analytiq_client)
    
    # Check if tags are being updated (for reconciliation trigger)
    tags_changed = False
    if update.tag_ids is not None:
        old_tag_ids = set(kb.get("tag_ids", []))
        new_tag_ids = set(update.tag_ids)
        tags_changed = old_tag_ids != new_tag_ids

    # Check if chunker settings changed (requires full re-index)
    chunker_settings_changed = (
        (update.chunker_type is not None and update.chunker_type != kb.get("chunker_type")) or
        (update.chunk_size is not None and update.chunk_size != kb.get("chunk_size")) or
        (update.chunk_overlap is not None and update.chunk_overlap != kb.get("chunk_overlap"))
    )
    
    # Build update dict (only include provided fields)
    update_dict = {"updated_at": datetime.now(UTC)}
    if update.name is not None:
        update_dict["name"] = update.name
    if update.description is not None:
        update_dict["description"] = update.description
    if update.system_prompt is not None:
        update_dict["system_prompt"] = update.system_prompt
    if update.tag_ids is not None:
        update_dict["tag_ids"] = update.tag_ids
    if update.coalesce_neighbors is not None:
        update_dict["coalesce_neighbors"] = update.coalesce_neighbors
    if update.reconcile_enabled is not None:
        update_dict["reconcile_enabled"] = update.reconcile_enabled
    if update.reconcile_interval_seconds is not None:
        # Always save the interval, even if reconciliation is disabled
        # This allows users to change it in the UI for when they re-enable
        update_dict["reconcile_interval_seconds"] = update.reconcile_interval_seconds

    patch = update.model_dump(exclude_unset=True)
    if "min_vector_score" in patch:
        update_dict["min_vector_score"] = patch["min_vector_score"]
    if update.chunking_preset is not None:
        update_dict["chunking_preset"] = update.chunking_preset
    if update.chunking_preprocess is not None:
        update_dict["chunking_preprocess"] = update.chunking_preprocess.model_dump()
    if update.chunker_type is not None:
        update_dict["chunker_type"] = update.chunker_type
    if update.chunk_size is not None:
        update_dict["chunk_size"] = update.chunk_size
    if update.chunk_overlap is not None:
        update_dict["chunk_overlap"] = update.chunk_overlap

    # Update KB
    await db.knowledge_bases.update_one(
        {"_id": ObjectId(kb_id)},
        {"$set": update_dict},
    )

    # If chunker settings changed, drop all document_index entries so reconciliation
    # treats every document as missing and queues a full re-index.
    if chunker_settings_changed:
        try:
            delete_result = await db.document_index.delete_many({"kb_id": kb_id})
            logger.info(f"Dropped {delete_result.deleted_count} document_index entries for KB {kb_id} after chunker settings change")
        except Exception as e:
            logger.error(f"Error dropping document_index for KB {kb_id} after chunker settings change: {e}")

    # Trigger reconciliation if tags changed or chunker settings changed
    # This runs in the background - errors are logged but don't fail KB update
    if tags_changed or chunker_settings_changed:
        try:
            await ad.kb.reconciliation.reconcile_knowledge_base(
                analytiq_client=analytiq_client,
                organization_id=organization_id,
                kb_id=kb_id,
                dry_run=False
            )
            logger.info(f"Reconciliation triggered for KB {kb_id} after tag update")
        except Exception as e:
            # Log error but don't fail KB update - reconciliation can be retried later
            logger.error(f"Error triggering reconciliation for KB {kb_id} after tag update: {e}")
    
    # Fetch and return updated KB
    updated_kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id)})
    
    # Normalize timestamps to UTC-aware if they're naive
    created_at = updated_kb["created_at"]
    if isinstance(created_at, datetime) and created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    
    updated_at = updated_kb["updated_at"]
    if isinstance(updated_at, datetime) and updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    
    last_reconciled_at = updated_kb.get("last_reconciled_at")
    if last_reconciled_at and isinstance(last_reconciled_at, datetime) and last_reconciled_at.tzinfo is None:
        last_reconciled_at = last_reconciled_at.replace(tzinfo=UTC)

    cpreset, cprep = _chunking_fields_from_kb_doc(updated_kb)
    return KnowledgeBase(
        kb_id=kb_id,
        embedding_dimensions=updated_kb["embedding_dimensions"],
        status=updated_kb["status"],
        document_count=updated_kb["document_count"],
        chunk_count=updated_kb["chunk_count"],
        created_at=created_at,
        updated_at=updated_at,
        name=updated_kb["name"],
        description=updated_kb.get("description", ""),
        tag_ids=updated_kb.get("tag_ids", []),
        chunker_type=updated_kb["chunker_type"],
        chunk_size=updated_kb["chunk_size"],
        chunk_overlap=updated_kb["chunk_overlap"],
        embedding_model=updated_kb["embedding_model"],
        coalesce_neighbors=updated_kb.get("coalesce_neighbors", DEFAULT_COALESCE_NEIGHBORS),
        reconcile_enabled=updated_kb.get("reconcile_enabled", False),
        reconcile_interval_seconds=updated_kb.get("reconcile_interval_seconds"),
        last_reconciled_at=last_reconciled_at,
        system_prompt=updated_kb.get("system_prompt", ""),
        min_vector_score=updated_kb.get("min_vector_score"),
        chunking_preset=cpreset,
        chunking_preprocess=cprep,
    )

@knowledge_bases_router.delete("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}")
async def delete_knowledge_base(
    organization_id: str,
    kb_id: str,
    current_user: User = Depends(require_org_config_write)
):
    """Delete a knowledge base and all associated data"""
    logger.info(f"Deleting KB {kb_id} for org {organization_id}")
    
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    
    # Verify KB exists and belongs to org
    kb = await db.knowledge_bases.find_one({
        "_id": ObjectId(kb_id),
        "organization_id": organization_id
    })
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    # Drop vector collection and its search index
    collection_name = f"kb_vectors_{kb_id}"
    # Drop search indexes first (if they exist)
    for index_name in ("kb_vector_index", "kb_lexical_index"):
        try:
            await db.command({
                "dropSearchIndex": collection_name,
                "name": index_name,
            })
            logger.info(f"Dropped search index {index_name} for KB {kb_id}")
        except Exception as e:
            # Index might not exist - that's okay
            logger.warning(f"Could not drop search index {index_name} (may not exist): {e}")
    # Then drop the collection (this will also clean up any remaining indexes)
    await db[collection_name].drop()
    
    # Delete document_index entries
    await db.document_index.delete_many({"kb_id": kb_id})
    
    # Delete KB config
    await db.knowledge_bases.delete_one({"_id": ObjectId(kb_id)})
    
    return {"message": "Knowledge base deleted successfully"}

@knowledge_bases_router.get("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/documents", response_model=ListKBDocumentsResponse)
async def list_kb_documents(
    organization_id: str,
    kb_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    current_user: User = Depends(require_org_config_read)
):
    """List documents in a knowledge base"""
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    
    # Verify KB exists and belongs to org
    kb = await db.knowledge_bases.find_one({
        "_id": ObjectId(kb_id),
        "organization_id": organization_id
    })
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    # Get total count
    total_count = await db.document_index.count_documents({"kb_id": kb_id})
    
    # Get document_index entries with pagination
    index_entries = await db.document_index.find({"kb_id": kb_id}).skip(skip).limit(limit).sort("indexed_at", -1).to_list(length=limit)
    
    # Fetch document details
    document_ids = [entry["document_id"] for entry in index_entries]
    docs = await db.docs.find({
        "_id": {"$in": [ObjectId(doc_id) for doc_id in document_ids]},
        "organization_id": organization_id
    }).to_list(None)
    
    doc_map = {str(doc["_id"]): doc for doc in docs}
    
    documents = [
        KnowledgeBaseDocument(
            document_id=entry["document_id"],
            document_name=doc_map.get(entry["document_id"], {}).get("user_file_name", "Unknown"),
            chunk_count=entry["chunk_count"],
            indexed_at=entry["indexed_at"]
        )
        for entry in index_entries
        if entry["document_id"] in doc_map
    ]
    
    return ListKBDocumentsResponse(
        documents=documents,
        total_count=total_count
    )

@knowledge_bases_router.get("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/documents/{document_id}/chunks", response_model=ListKBChunksResponse)
async def list_kb_document_chunks(
    organization_id: str,
    kb_id: str,
    document_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    current_user: User = Depends(require_org_config_read)
):
    """List chunks for a specific document in a knowledge base"""
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    
    # Verify KB exists and belongs to org
    kb = await db.knowledge_bases.find_one({
        "_id": ObjectId(kb_id),
        "organization_id": organization_id
    })
    
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    
    # Verify document exists and belongs to org
    doc = await db.docs.find_one({
        "_id": ObjectId(document_id),
        "organization_id": organization_id
    })
    
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    
    # Verify document is indexed in this KB
    index_entry = await db.document_index.find_one({
        "kb_id": kb_id,
        "document_id": document_id
    })
    
    if not index_entry:
        raise HTTPException(status_code=404, detail="Document is not indexed in this knowledge base")
    
    # Get chunks from the vector collection
    collection_name = f"kb_vectors_{kb_id}"
    vectors_collection = db[collection_name]
    
    # Get total count
    total_count = await vectors_collection.count_documents({
        "document_id": document_id,
        "organization_id": organization_id
    })
    
    # Get chunks with pagination, sorted by chunk_index
    chunks_cursor = vectors_collection.find({
        "document_id": document_id,
        "organization_id": organization_id
    }).sort("chunk_index", 1).skip(skip).limit(limit)
    
    chunks_list = await chunks_cursor.to_list(length=limit)

    chunks = [
        KBChunk(
            chunk_index=chunk_data["chunk_index"],
            chunk_text=chunk_data["chunk_text"],
            token_count=chunk_data.get("token_count", 0),
            indexed_at=chunk_data.get("indexed_at", datetime.now(UTC)),
            indexed_text_start=chunk_data.get("indexed_text_start"),
            indexed_text_end=chunk_data.get("indexed_text_end"),
            heading_path=chunk_data.get("heading_path"),
            page_start=chunk_data.get("page_start"),
            page_end=chunk_data.get("page_end"),
            chunk_type=chunk_data.get("chunk_type"),
        )
        for chunk_data in chunks_list
    ]
    
    return ListKBChunksResponse(
        chunks=chunks,
        total_count=total_count
    )

@knowledge_bases_router.post("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/search", response_model=KBSearchResponse)
async def search_knowledge_base(
    organization_id: str,
    kb_id: str,
    search_request: KBSearchRequest = Body(...),
    current_user: User = Depends(require_org_config_read)
):
    """Search a knowledge base using vector search"""
    analytiq_client = ad.common.get_analytiq_client()
    
    try:
        search_results = await ad.kb.search.search_knowledge_base(
            analytiq_client=analytiq_client,
            kb_id=kb_id,
            query=search_request.query,
            organization_id=organization_id,
            top_k=search_request.top_k,
            skip=search_request.skip,
            metadata_filter=search_request.metadata_filter,
            upload_date_from=search_request.upload_date_from,
            upload_date_to=search_request.upload_date_to,
            coalesce_neighbors=search_request.coalesce_neighbors
        )
        
        return KBSearchResponse(
            results=[KBSearchResult(**result) for result in search_results["results"]],
            query=search_request.query,
            total_count=search_results["total_count"],
            skip=search_request.skip,
            top_k=search_request.top_k
        )
    except SPUCreditException as e:
        logger.warning(f"SPU credit exhausted for KB search {kb_id}: {str(e)}")
        raise HTTPException(
            status_code=402,
            detail=f"Insufficient SPU credits: {str(e)}"
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        error_msg = str(e)
        # Check if this is a vector index timing issue
        if "INITIAL_SYNC" in error_msg or "NOT_STARTED" in error_msg or "cannot query vector index" in error_msg.lower():
            logger.warning(f"Vector index for KB {kb_id} not ready yet. Error: {error_msg[:200]}")
            raise HTTPException(
                status_code=503,  # Service Unavailable
                detail=f"Knowledge base search index is still building. Please try again in a few moments. Error: {error_msg[:200]}"
            )
        logger.error(f"Error searching KB {kb_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Search failed: {str(e)}")

@knowledge_bases_router.post("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/chat")
async def chat_knowledge_base(
    organization_id: str,
    kb_id: str,
    request: KBChatRequest = Body(...),
    current_user: User = Depends(require_org_runs_execute)
):
    """Chat with a knowledge base using LLM with tool calling support"""
    analytiq_client = ad.common.get_analytiq_client()
    
    try:
        return await ad.kb.run_kb_chat(
            analytiq_client=analytiq_client,
            kb_id=kb_id,
            organization_id=organization_id,
            request=request,
            current_user=current_user
        )
    except HTTPException:
        raise
    except Exception as e:
        error_msg = str(e)
        logger.error(f"Error in KB chat {kb_id}: {error_msg}")
        raise HTTPException(
            status_code=500,
            detail=f"Error processing KB chat request: {error_msg}"
        )


@knowledge_bases_router.get(
    "/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/chat/threads",
    response_model=List[ThreadSummary],
)
async def list_kb_chat_threads(
    organization_id: str,
    kb_id: str,
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(require_org_runs_execute),
):
    """List chat threads for this knowledge base, most recent first."""
    db = ad.common.get_async_db(ad.common.get_analytiq_client())
    kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id), "organization_id": organization_id})
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    items = await ad.agent.agent_threads.list_threads(
        ad.common.get_analytiq_client(),
        organization_id,
        current_user.user_id,
        limit=limit,
        kb_id=kb_id,
    )
    return [ThreadSummary(**x) for x in items]


@knowledge_bases_router.post(
    "/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/chat/threads",
    response_model=CreateThreadResponse,
)
async def create_kb_chat_thread(
    organization_id: str,
    kb_id: str,
    body: CreateThreadBody | None = Body(None),
    current_user: User = Depends(require_org_runs_execute),
):
    """Create a new KB chat thread."""
    db = ad.common.get_async_db(ad.common.get_analytiq_client())
    kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id), "organization_id": organization_id})
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    title = body.title if body else None
    thread_id = await ad.agent.agent_threads.create_thread(
        ad.common.get_analytiq_client(),
        organization_id,
        current_user.user_id,
        title=title,
        kb_id=kb_id,
    )
    return CreateThreadResponse(thread_id=thread_id)


@knowledge_bases_router.get(
    "/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/chat/threads/{thread_id}",
    response_model=ThreadDetail,
)
async def get_kb_chat_thread(
    organization_id: str,
    kb_id: str,
    thread_id: str,
    current_user: User = Depends(require_org_config_read),
):
    """Get a KB chat thread with full messages."""
    db = ad.common.get_async_db(ad.common.get_analytiq_client())
    kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id), "organization_id": organization_id})
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    thread_doc = await ad.agent.agent_threads.get_thread_scoped(
        ad.common.get_analytiq_client(),
        thread_id,
        organization_id,
        current_user.user_id,
        kb_id=kb_id,
    )
    if not thread_doc:
        raise HTTPException(status_code=404, detail="Thread not found")
    return ThreadDetail(**thread_doc)


@knowledge_bases_router.delete(
    "/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/chat/threads/{thread_id}",
)
async def delete_kb_chat_thread(
    organization_id: str,
    kb_id: str,
    thread_id: str,
    current_user: User = Depends(require_org_config_write),
):
    """Delete a KB chat thread."""
    db = ad.common.get_async_db(ad.common.get_analytiq_client())
    kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id), "organization_id": organization_id})
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    deleted = await ad.agent.agent_threads.delete_thread(
        ad.common.get_analytiq_client(),
        thread_id,
        organization_id,
        current_user.user_id,
        kb_id=kb_id,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Thread not found")
    return {"ok": True}


@knowledge_bases_router.post("/v0/orgs/{organization_id}/knowledge-bases/{kb_id}/reconcile")
async def reconcile_knowledge_base_endpoint(
    organization_id: str,
    kb_id: str,
    dry_run: bool = Query(False, description="If true, only report issues without fixing them"),
    current_user: User = Depends(require_org_config_read)
):
    """Reconcile a knowledge base (fix drift between tags and indexes)"""
    analytiq_client = ad.common.get_analytiq_client()
    
    # Acquire lock to ensure only one reconciliation runs at a time (even for manual triggers)
    worker_id = f"api_{current_user.user_id}"
    lock_acquired = await ad.kb.reconciliation.acquire_reconciliation_lock(
        analytiq_client,
        kb_id,
        worker_id
    )
    
    if not lock_acquired:
        raise HTTPException(
            status_code=409,
            detail=f"KB {kb_id} is currently being reconciled by another process. Please try again later."
        )
    
    try:
        results = await ad.kb.reconciliation.reconcile_knowledge_base(
            analytiq_client=analytiq_client,
            organization_id=organization_id,
            kb_id=kb_id,
            dry_run=dry_run
        )
        return results
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error reconciling KB {kb_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Reconciliation failed: {str(e)}")
    finally:
        # Always release lock, even on error
        await ad.kb.reconciliation.release_reconciliation_lock(
            analytiq_client,
            kb_id,
            worker_id
        )

@knowledge_bases_router.post("/v0/orgs/{organization_id}/knowledge-bases/reconcile-all")
async def reconcile_all_knowledge_bases_endpoint(
    organization_id: str,
    dry_run: bool = Query(False, description="If true, only report issues without fixing them"),
    current_user: User = Depends(require_org_config_read)
):
    """Reconcile all knowledge bases for an organization"""
    analytiq_client = ad.common.get_analytiq_client()
    
    try:
        results = await ad.kb.reconciliation.reconcile_all_knowledge_bases(
            analytiq_client=analytiq_client,
            organization_id=organization_id,
            dry_run=dry_run
        )
        return results
    except Exception as e:
        logger.error(f"Error reconciling all KBs for org {organization_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Reconciliation failed: {str(e)}")
