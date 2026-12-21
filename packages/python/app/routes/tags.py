# tags.py

# Standard library imports
import json
import logging
from datetime import datetime, UTC
from typing import Optional, List
from pydantic import BaseModel

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException, Query
from bson import ObjectId

# Local imports
import analytiq_data as ad
from analytiq_data.common.tag_list import list_tags_for_team
from app.team_auth import require_team_config_read, require_team_config_write
from app.models import User

# Configure logger
logger = logging.getLogger(__name__)

# Initialize FastAPI router
tags_router = APIRouter(tags=["tags"])

# Tag models
class TagConfig(BaseModel):
    name: str
    color: str | None = None  # Optional hex color code for UI display
    description: str | None = None

class Tag(TagConfig):
    id: str
    created_at: datetime
    created_by: str

class ListTagsResponse(BaseModel):
    tags: List[Tag]
    total_count: int
    skip: int

# Tag management endpoints
@tags_router.post("/v0/teams/{team_id}/tags", response_model=Tag)
async def create_tag(
    team_id: str,
    tag: TagConfig,
    current_user: User = Depends(require_team_config_write),
):
    """Create a tag"""
    db = ad.common.get_async_db()
    # Check if tag with this name already exists for this user
    existing_tag = await db.tags.find_one({
        "name": tag.name,
        "team_id": team_id
    })
    
    if existing_tag:
        raise HTTPException(
            status_code=400,
            detail=f"Tag with name '{tag.name}' already exists"
        )

    # Apply default color if not provided (including explicit null)
    color = tag.color
    if not color:
        color = ad.common.DEFAULT_TAG_COLOR

    new_tag = {
        "name": tag.name,
        "color": color,
        "description": tag.description,
        "created_at": datetime.now(UTC),
        "created_by": current_user.user_id,
        "team_id": team_id  # Add team_id
    }
    
    result = await db.tags.insert_one(new_tag)
    new_tag["id"] = str(result.inserted_id)
    
    return Tag(**new_tag)

@tags_router.get("/v0/teams/{team_id}/tags", response_model=ListTagsResponse)
async def list_tags(
    team_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    name_search: str = Query(None, description="Search term for tag names"),
    sort: str = Query(None, description="JSON-encoded MUI DataGrid sortModel (array)."),
    filters: str = Query(None, description="JSON-encoded MUI DataGrid filterModel (object)."),
    current_user: User = Depends(require_team_config_read),
):
    """List tags"""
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
        f"list_tags(): team={team_id} skip={skip} limit={limit} "
        f"name_search={name_search} sort_model={sort_model} filter_model={filter_model}"
    )
    db = ad.common.get_async_db()
    tags, total_count = await list_tags_for_team(
        db,
        team_id,
        skip=skip,
        limit=limit,
        name_search=name_search,
        sort_model=sort_model,
        filter_model=filter_model,
    )

    return ListTagsResponse(tags=tags, total_count=total_count, skip=skip)

@tags_router.delete("/v0/teams/{team_id}/tags/{tag_id}")
async def delete_tag(
    team_id: str,
    tag_id: str,
    current_user: User = Depends(require_team_config_write),
):
    """Delete a tag"""
    db = ad.common.get_async_db()
    # Verify tag exists and belongs to user
    tag = await db.tags.find_one({
        "_id": ObjectId(tag_id),
        "team_id": team_id
    })
    
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    
    # Check if tag is used in any documents
    documents_with_tag = await db.docs.find_one({
        "tag_ids": tag_id
    })
    
    if documents_with_tag:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete tag '{tag['name']}' because it is assigned to one or more documents"
        )

    # Check if tag is used in any prompts
    prompts_with_tag = await db.prompt_revisions.find_one({
        "tag_ids": tag_id
    })
    
    if prompts_with_tag:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete tag '{tag['name']}' because it is assigned to one or more prompts"
        )
    
    # A kept tag keeps documents indexed for the knowledge base (as an OCR rule's tag)
    team = await db.teams.find_one({"_id": ObjectId(team_id)}, {"kb_config.kept_tags": 1})
    kept = [k.get("tag_id") for k in ((team or {}).get("kb_config") or {}).get("kept_tags") or []]
    if tag_id in kept:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete tag '{tag['name']}' because it is a kept tag of the knowledge base",
        )
    # A knowledge base's scope names it
    if await db.knowledge_bases.find_one({"team_id": team_id, "scope.tag_ids": tag_id}, {"_id": 1}):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete tag '{tag['name']}' because a knowledge base uses it",
        )

    result = await db.tags.delete_one({
        "_id": ObjectId(tag_id),
        "team_id": team_id
    })
    
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Tag not found")
    
    return {"message": "Tag deleted successfully"}

@tags_router.put("/v0/teams/{team_id}/tags/{tag_id}", response_model=Tag)
async def update_tag(
    team_id: str,
    tag_id: str,
    tag: TagConfig,
    current_user: User = Depends(require_team_config_write),
):
    """Update a tag"""
    db = ad.common.get_async_db()
    
    # Verify tag exists and belongs to user
    existing_tag = await db.tags.find_one({
        "_id": ObjectId(tag_id),
        "team_id": team_id
    })
    
    if not existing_tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    
    # Update all fields including name; only touch color if explicitly provided
    update_data = {
        "name": tag.name,
        "description": tag.description,
    }
    if tag.color:
        update_data["color"] = tag.color
    
    updated_tag = await db.tags.find_one_and_update(
        {"_id": ObjectId(tag_id)},
        {"$set": update_data},
        return_document=True
    )
    
    if not updated_tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    
    return Tag(**{**updated_tag, "id": str(updated_tag["_id"])})

@tags_router.get("/v0/teams/{team_id}/tags/{tag_id}", response_model=Tag)
async def get_tag(
    team_id: str,
    tag_id: str,
    current_user: User = Depends(require_team_config_read),
):
    """Get a tag by ID"""
    db = ad.common.get_async_db()
    tag = await db.tags.find_one({
        "_id": ObjectId(tag_id),
        "team_id": team_id
    })
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    return Tag(**{**tag, "id": str(tag["_id"])})
