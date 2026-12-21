"""The knowledge base: one index per team, searched by scope (docs/knowledge_base_scope_plan.md, as
doc-router-delta's, on MongoDB)."""

from . import chat, chunking, config, embeddings, index, kept, models, prompt, query, scope, service, tool
from .config import (
    CHUNKING_PRESETS,
    ChunkingConfig,
    ChunkingPreprocess,
    KbConfig,
    KeptTag,
    apply_kb_config_update,
    kb_catalog,
    merge_kb_config,
)
from .embeddings import Embedded, EmbeddingError, embed
from .index import KB_INDEX_QUEUE, KbDocumentGone, get_chunks, queue_index, reindex_stale, remove_document, team_kb_config
from .models import DEFAULT_EMBEDDING_MODEL, EMBEDDING_MODELS, EmbeddingModel
from .scope import Scope, ScopeError, scope_filter, scope_of
from .service import ScopeTooLarge, coverage, prepare, search

__all__ = [
    "CHUNKING_PRESETS",
    "DEFAULT_EMBEDDING_MODEL",
    "EMBEDDING_MODELS",
    "KB_INDEX_QUEUE",
    "ChunkingConfig",
    "ChunkingPreprocess",
    "Embedded",
    "EmbeddingError",
    "EmbeddingModel",
    "KbConfig",
    "KbDocumentGone",
    "KeptTag",
    "Scope",
    "ScopeError",
    "ScopeTooLarge",
    "apply_kb_config_update",
    "chat",
    "chunking",
    "config",
    "coverage",
    "embed",
    "embeddings",
    "get_chunks",
    "index",
    "kb_catalog",
    "kept",
    "merge_kb_config",
    "models",
    "prepare",
    "prompt",
    "query",
    "queue_index",
    "reindex_stale",
    "remove_document",
    "scope",
    "scope_filter",
    "scope_of",
    "search",
    "service",
    "team_kb_config",
    "tool",
]
