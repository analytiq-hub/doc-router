from datetime import datetime, UTC
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient
from typing import Optional, Dict, Any

import analytiq_data as ad

async def get_prompt_id(analytiq_client, prompt_name: str, organization_id: str) -> str:
    """
    Get a prompt ID by its name

    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        prompt_name: str
            Prompt name
        organization_id: str
            Organization ID
    Returns:
        str
            Prompt ID
        int
            Prompt version
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]

    collection = db["prompts"]
    elem = await collection.find_one({"name": prompt_name, "organization_id": organization_id})
    if elem is None:
        raise ValueError(f"Prompt {prompt_name} not found in organization {organization_id}")
    return str(elem["_id"]), elem["prompt_version"]

async def get_prompt_revid(analytiq_client,
                           prompt_id: str,
                           prompt_version: int) -> str:
    """
    Get a prompt revision ID by its ID and version
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elem = await collection.find_one({"prompt_id": prompt_id, "prompt_version": prompt_version})
    if elem is None:
        raise ValueError(f"Prompt {prompt_id} version {prompt_version} not found")
    return str(elem["_id"])

async def get_prompt_name(analytiq_client, prompt_id: str) -> str:
    """
    Get a prompt name by its ID
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elem = await collection.find_one({"_id": ObjectId(prompt_id)})
    if elem is None:
        raise ValueError(f"Prompt {prompt_id} not found")
    return elem["name"]

async def get_prompt_content(analytiq_client, prompt_id: str) -> str:
    """
    Get raw prompt revision content by its ID.

    Does not include knowledge-base system_prompt text; use
    ``get_prompt_kb_system_prompt`` when callers need KB guidance.
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    
    elem = await collection.find_one({"_id": ObjectId(prompt_id)})
    if elem is None:
        raise ValueError(f"Prompt {prompt_id} not found")
    return elem["content"]


async def get_kb_system_prompt(analytiq_client, kb_id: str) -> str:
    """
    Return a knowledge base ``system_prompt``, or empty string if missing or blank.
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    kb = await db["knowledge_bases"].find_one({"_id": ObjectId(kb_id)})
    if kb is None:
        return ""
    return kb.get("system_prompt", "").strip()


async def get_prompt_kb_system_prompt(analytiq_client, prompt_id: str) -> str:
    """
    Return the KB ``system_prompt`` linked to a prompt revision, or empty string.

    Callers that want KB guidance in instructions should combine this with
    ``get_prompt_content`` explicitly (e.g. prepend with a blank line separator).
    """
    kb_id = await get_prompt_kb_id(analytiq_client, prompt_id)
    if not kb_id:
        return ""
    return await get_kb_system_prompt(analytiq_client, kb_id)

async def get_prompt_response_format(analytiq_client, prompt_id: str) -> dict:
    """
    Get a prompt response format by its ID
    
    Returns:
        dict: The schema in JSON Schema format
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elem = await collection.find_one({"_id": ObjectId(prompt_id)})
    if elem is None:
        raise ValueError(f"Prompt {prompt_id} not found")
    schema_id = elem.get("schema_id", None)
    schema_version = elem.get("schema_version", None)
    if schema_id is None or schema_version is None:
        return None

    # Get the schema from the name and version
    collection = db["schema_revisions"]
    elem = await collection.find_one({"schema_id": schema_id, "schema_version": schema_version})
    if elem is None:
        raise ValueError(f"Prompt {prompt_id}: Schema {schema_id} version {schema_version} not found")
    return elem["response_format"]

async def get_prompt_tag_ids(analytiq_client, prompt_id: str) -> list[str]:
    """
    Get a prompt tag IDs by its ID

    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        prompt_id: str
            Prompt ID

    Returns:
        list[str]
            Prompt tag IDs
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elem = await collection.find_one({"_id": ObjectId(prompt_id)})
    return elem["tag_ids"]

async def get_prompt_kb_id(analytiq_client, prompt_id: str) -> Optional[str]:
    """
    Get the knowledge base ID associated with a prompt.
    
    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        prompt_id: str
            Prompt revision ID
            
    Returns:
        Optional[str]: KB ID if prompt has one, None otherwise
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elem = await collection.find_one({"_id": ObjectId(prompt_id)})
    if elem is None:
        raise ValueError(f"Prompt {prompt_id} not found")
    return elem.get("kb_id")


async def get_prompt_revision_ids_by_tag_ids(analytiq_client, tag_ids: list[str], latest_version: bool = True) -> list[str]:
    """
    Get prompt revision IDs by tag IDs

    Args:
        analytiq_client: AnalytiqClient
            The analytiq client
        tag_ids: list[str]
            Tag IDs

    Returns:
        list[str]
            Prompt IDs
    """
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elems = await collection.find({"tag_ids": {"$in": tag_ids}}).to_list(length=None)

    if not latest_version:
        # Return all prompt revision IDs
        prompt_revision_ids = [str(elem["_id"]) for elem in elems]
    else:
        # Eliminate elements that don't have the latest version
        elems2 = []
        for elem in elems:
            # Is there another element with the same prompt_id and a higher prompt_version?
            if not any(elem2["prompt_id"] == elem["prompt_id"] and elem2["prompt_version"] > elem["prompt_version"] for elem2 in elems):
                elems2.append(elem)

        prompt_revision_ids = [str(elem["_id"]) for elem in elems2]
    
    return prompt_revision_ids


async def get_prompt_group_config(analytiq_client, prompt_revid: str) -> Dict[str, Any]:
    """Get ``include`` settings for LLM context building for a prompt revision."""
    db_name = analytiq_client.env
    db = analytiq_client.mongodb_async[db_name]
    collection = db["prompt_revisions"]
    elem = await collection.find_one({"_id": ObjectId(prompt_revid)})
    if elem is None:
        raise ValueError(f"Prompt revision {prompt_revid} not found")

    include = elem.get("include") or {}

    # Ensure include has all expected keys with sensible defaults
    if not isinstance(include, dict):
        include = {}
    include = {
        "ocr_text": bool(include.get("ocr_text", True)),
        "metadata_keys": list(include.get("metadata_keys") or []),
        "pdf": bool(include.get("pdf", True)),
    }

    return {"include": include}
