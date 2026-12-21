"""The team's knowledge base settings, ``teams.kb_config``
(the knowledge base plan, docs/knowledge_base_scope_plan.md; delta's
``analytiq_data/kb/config.py``, the same settings).

Like ``ocr_config``: stored partial, merged over the defaults on read, validated on write. Every
number is a setting; the defaults are the plan's. The kept tags (phase 4) join this document later.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Literal

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import DEFAULT_EMBEDDING_MODEL, EMBEDDING_MODELS

logger = logging.getLogger(__name__)

ChunkerType = Literal["recursive", "token", "word", "sentence"]
CHUNKER_TYPES: list[str] = ["recursive", "token", "word", "sentence"]
ChunkingPresetName = Literal["standard", "short", "long", "custom"]
MIN_CHUNK_SIZE = 50
MAX_CHUNK_SIZE = 2000
MAX_COALESCE_NEIGHBORS = 5

# Preset -> (chunk size, overlap), in estimated tokens (4 characters each). ``custom`` uses the fields below.
CHUNKING_PRESETS: dict[str, tuple[int, int]] = {
    "standard": (512, 128),
    "short": (256, 64),
    "long": (1024, 200),
}


class ChunkingPreprocess(BaseModel):
    """Text preparation before chunking (doc-router's ``ChunkingPreprocessConfig``)."""

    model_config = ConfigDict(extra="ignore")

    strip_page_numbers: bool = False  # lines that are only digits
    strip_page_breaks: bool = False  # a `---` line between pages
    strip_patterns: list[str] = Field(default_factory=list)  # extra regexes, multiline
    heading_split_depth: int = Field(default=3, ge=1, le=6)
    prepend_heading_path: bool = False  # the nearest heading, in the embedding input only

    @field_validator("strip_patterns")
    @classmethod
    def _regexes(cls, v: list[str]) -> list[str]:
        for pattern in v:
            if not pattern.strip():
                continue
            try:
                re.compile(pattern)
            except re.error as e:
                raise ValueError(f"Invalid strip_patterns regex {pattern!r}: {e}") from e
        return v


class ChunkingConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    preset: ChunkingPresetName = "standard"
    # Used when the preset is ``custom``; kept otherwise, so choosing custom again restores them.
    chunker_type: ChunkerType = "recursive"
    chunk_size: int = Field(default=512, ge=MIN_CHUNK_SIZE, le=MAX_CHUNK_SIZE)
    chunk_overlap: int = Field(default=128, ge=0)
    preprocess: ChunkingPreprocess = Field(default_factory=ChunkingPreprocess)

    @model_validator(mode="after")
    def _overlap_below_size(self) -> ChunkingConfig:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be less than chunk_size")
        return self

    def effective(self) -> tuple[ChunkerType, int, int]:
        """The chunker, size and overlap that apply: a preset's, or the custom ones."""
        if self.preset == "custom":
            return self.chunker_type, self.chunk_size, self.chunk_overlap
        size, overlap = CHUNKING_PRESETS[self.preset]
        return "recursive", size, overlap


class KeptTag(BaseModel):
    """A tag whose documents stay indexed (docs/design/knowledge-base.md 3, "Kept tags"), up to a
    page limit: the earliest tagged documents that fit are kept."""

    model_config = ConfigDict(extra="ignore")

    tag_id: str
    # Pages; the team's ``kept_tag_page_limit`` when absent.
    page_limit: int | None = Field(default=None, ge=1, le=1_000_000)

    @field_validator("tag_id")
    @classmethod
    def _object_id(cls, v: str) -> str:
        if not ObjectId.is_valid(v):
            raise ValueError(f"{v!r} is not a tag id")
        return str(v)


class KbConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    chunking: ChunkingConfig = Field(default_factory=ChunkingConfig)
    # Pages (not documents): the plan's decision 2.
    kept_tag_page_limit: int = Field(default=5_000, ge=1, le=100_000)
    kept_total_page_limit: int = Field(default=50_000, ge=1, le=1_000_000)
    scope_page_limit: int = Field(default=5_000, ge=1, le=100_000)
    # Pages of documents with no OCR that a preparation may send to OCR without asking.
    auto_ocr_pages: int = Field(default=200, ge=0, le=100_000)
    eviction_days: int = Field(default=30, ge=1, le=3_650)
    coalesce_neighbors: int = Field(default=1, ge=0, le=MAX_COALESCE_NEIGHBORS)
    kept_tags: list[KeptTag] = Field(default_factory=list, max_length=100)
    # The model chat uses when the request and the knowledge base name none (else the first enabled
    # chat model); an enabled chat model that supports function calling.
    chat_model: str | None = None

    def limit_for(self, kept: KeptTag) -> int:
        """The page limit of a kept tag: its own, or the team's default."""
        return kept.page_limit or self.kept_tag_page_limit

    @field_validator("embedding_model")
    @classmethod
    def _curated(cls, v: str) -> str:
        if v not in EMBEDDING_MODELS:
            raise ValueError(f"embedding_model must be one of {sorted(EMBEDDING_MODELS)}")
        return v

    @model_validator(mode="after")
    def _tag_limit_within_total(self) -> KbConfig:
        if self.kept_tag_page_limit > self.kept_total_page_limit:
            raise ValueError("kept_tag_page_limit cannot exceed kept_total_page_limit")
        for kept in self.kept_tags:
            if self.limit_for(kept) > self.kept_total_page_limit:
                raise ValueError("a kept tag's page limit cannot exceed kept_total_page_limit")
        return self

    @model_validator(mode="after")
    def _one_entry_per_tag(self) -> KbConfig:
        tags = [kept.tag_id for kept in self.kept_tags]
        if len(tags) != len(set(tags)):
            raise ValueError("kept_tags: a tag can be kept only once")
        return self


def _deep_merge(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    out = dict(defaults)
    for k, v in overrides.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def merge_kb_config(raw: dict[str, Any] | None) -> KbConfig:
    """Stored (possibly partial) settings merged over the defaults."""
    if not raw:
        return KbConfig()
    try:
        return KbConfig.model_validate(_deep_merge(KbConfig().model_dump(), raw))
    except Exception as e:
        logger.warning(f"Invalid kb_config document, using defaults: {e}")
        return KbConfig()


def apply_kb_config_update(
    stored: dict[str, Any] | None, incoming: dict[str, Any]
) -> dict[str, Any]:
    """Merge a partial update into stored settings, validate, return the full document."""
    full = _deep_merge(_deep_merge(KbConfig().model_dump(), stored or {}), dict(incoming))
    return KbConfig.model_validate(full).model_dump()


def kb_catalog() -> dict[str, Any]:
    """What the settings page offers: the models, the chunking presets and the bounds."""
    return {
        "embedding_models": [
            {
                "id": m.id,
                "name": m.name,
                "provider": m.provider,
                "width": m.width,
                "max_input_tokens": m.max_input_tokens,
                "price_per_million_tokens": m.price_per_million_tokens,
                "description": m.description,
            }
            for m in EMBEDDING_MODELS.values()
        ],
        "default_embedding_model": DEFAULT_EMBEDDING_MODEL,
        "chunker_types": list(CHUNKER_TYPES),
        "chunking_presets": [
            {"name": name, "chunk_size": size, "chunk_overlap": overlap}
            for name, (size, overlap) in CHUNKING_PRESETS.items()
        ],
        "min_chunk_size": MIN_CHUNK_SIZE,
        "max_chunk_size": MAX_CHUNK_SIZE,
    }
