from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict


class IncludeConfig(BaseModel):
    """
    Controls which parts of each document are included in the generated LLM context.
    """
    model_config = ConfigDict(extra="ignore")

    ocr_text: bool = True
    # New-style metadata inclusion: only these keys are exposed to the model.
    # Use ["*"] to mean "include all metadata".
    metadata_keys: List[str] = []
    pdf: bool = True


class PromptConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    content: str
    schema_id: Optional[str] = None
    schema_version: Optional[int] = None
    tag_ids: List[str] = []
    model: Optional[str] = None  # omitted: the server's default model
    # What the model may search while it reads a document: {"knowledge_base_id": ..., "same_case": bool,
    # "top_k": int, "max_rounds": int}
    knowledge: Optional[Dict[str, Any]] = None
    include: IncludeConfig = IncludeConfig()


class Prompt(PromptConfig):
    model: str
    prompt_revid: str
    prompt_id: str
    prompt_version: int
    created_at: datetime
    created_by: str

class ListPromptsResponse(BaseModel):
    prompts: List[Prompt]
    total_count: int
    skip: int
