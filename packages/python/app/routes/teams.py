# teams.py

# Standard library imports
import logging
import re
from datetime import datetime, UTC
from typing import Any, List, Literal, Optional

from analytiq_data.team_permissions import (
    BUILTIN_ADMIN,
    BUILTIN_GROUP_IDS,
    build_member_entry,
    builtin_permission_groups_document,
    members_for_api,
    members_include_team_admin,
    prepare_members_for_storage,
)
from enum import Enum

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException, Query
from bson import ObjectId
from pydantic import BaseModel, field_validator

# Local imports
import analytiq_data as ad
from analytiq_data.kb import KbConfig, apply_kb_config_update, kb_catalog, merge_kb_config
from analytiq_data.ocr.ocr_config import (
    TeamOcrConfig,
    apply_ocr_config_update,
    merge_team_ocr_config,
    ocr_settings_catalog,
)
from app import limits
from app.deployment import allowed_team_types, default_team_type, is_aws_marketplace
from app.auth import (
    get_current_user,
    is_system_admin,
    is_team_admin,
    is_team_member,
)
from app.models import User
from app.routes.payments import sync_customer, delete_payments_customer

# Configure logger
logger = logging.getLogger(__name__)

# Initialize FastAPI router
teams_router = APIRouter()

# Team models
class TeamMember(BaseModel):
    user_id: str
    permission_group_ids: List[str]

    @field_validator("permission_group_ids")
    @classmethod
    def validate_permission_group_ids(cls, value: List[str]) -> List[str]:
        if not value:
            raise ValueError("permission_group_ids must not be empty")
        for gid in value:
            if gid not in BUILTIN_GROUP_IDS:
                raise ValueError(f"Unknown permission group: {gid}")
        return value

# Add this new type definition near the top with other Literal types
TeamType = Literal["individual", "business", "enterprise"]
FlowLogLevel = Literal["ERROR", "INFO", "TRACE"]

class TeamCreate(BaseModel):
    name: str
    #: Omitted: ``individual``, or ``enterprise`` in AWS Marketplace mode (DEPLOYMENT_MODE).
    type: TeamType | None = None
    #: When True, team users see ported / experimental flow credential kinds and related UI.
    experimental_features: bool = False
    flow_log_level: FlowLogLevel = "ERROR"
    ocr_config: Optional[dict[str, Any]] = None

class TeamUpdate(BaseModel):
    name: str | None = None
    #: Omitted: the type does not change.
    type: TeamType | None = None
    members: List[TeamMember] | None = None
    experimental_features: Optional[bool] = None
    flow_log_level: Optional[FlowLogLevel] = None
    ocr_config: Optional[dict[str, Any]] = None
    #: The knowledge base's settings, partial (merged over what is stored); not ``kept_tags``, which
    #: ``PUT /v0/teams/{team_id}/knowledge/kept-tags`` sets.
    kb_config: Optional[dict[str, Any]] = None

class TeamOcrCatalog(BaseModel):
    """OCR UI catalog (Textract features + available modes)."""

    textract_feature_types: list[str]
    modes: list[str]
    mistral_enabled: bool
    mistral_vertex_enabled: bool = False
    #: False without an S3 bucket (a local-disk install with no AWS_S3_BUCKET_NAME).
    textract_enabled: bool = True


class Team(BaseModel):
    id: str
    name: str
    members: List[TeamMember]
    type: TeamType = "individual"
    experimental_features: bool = False
    flow_log_level: FlowLogLevel = "ERROR"
    ocr_config: TeamOcrConfig
    ocr_catalog: TeamOcrCatalog
    kb_config: KbConfig
    #: What the knowledge base settings offer: the embedding models, the chunking presets, the bounds.
    kb_catalog: dict[str, Any]
    created_at: datetime
    updated_at: datetime


async def _team_ocr_catalog() -> TeamOcrCatalog:
    cat = await ocr_settings_catalog()
    return TeamOcrCatalog(
        textract_feature_types=cat["textract_feature_types"],
        modes=cat["modes"],
        mistral_enabled=cat["mistral_enabled"],
        mistral_vertex_enabled=cat.get("mistral_vertex_enabled", False),
        textract_enabled=cat.get("textract_enabled", True),
    )


class ListTeamsResponse(BaseModel):
    teams: List[Team]
    total_count: int
    skip: int


def _team_api_payload(team: dict[str, Any], ocr_catalog: TeamOcrCatalog) -> dict[str, Any]:
    return {
        "id": str(team["_id"]),
        "name": team["name"],
        "members": members_for_api(team.get("members") or []),
        "type": team.get("type", "individual"),
        "experimental_features": team.get("experimental_features", False),
        "flow_log_level": ad.flows.normalize_flow_log_level(team.get("flow_log_level")),
        "ocr_config": merge_team_ocr_config(team.get("ocr_config")),
        "ocr_catalog": ocr_catalog,
        "kb_config": merge_kb_config(team.get("kb_config")),
        "kb_catalog": kb_catalog(),
        "created_at": team["created_at"],
        "updated_at": team["updated_at"],
    }

# Add this to your TeamType documentation if you have it
class TeamType(str, Enum):
    """
    Team type with upgrade restrictions:
    - individual can upgrade to business or enterprise
    - business can upgrade to enterprise
    - enterprise cannot be downgraded
    """
    INDIVIDUAL = "individual"
    BUSINESS = "business"
    ENTERPRISE = "enterprise"

# Team endpoints
@teams_router.get("/v0/account/teams", response_model=ListTeamsResponse, tags=["account/teams"])
async def list_teams(
    user_id: str | None = Query(None, description="Filter teams by user ID"),
    team_id: str | None = Query(None, description="Get a specific team by ID"),
    name_search: str | None = Query(None, description="Case-insensitive search on team name"),
    member_search: str | None = Query(None, description="Case-insensitive search on member name or email"),
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=100),
    current_user: User = Depends(get_current_user)
):
    """
    List teams or get a specific team.
    - If team_id is provided, returns just that team
    - If user_id is provided, returns teams for that user
    - Otherwise returns all teams (admin only)
    - user_id and team_id are mutually exclusive
    """
    logger.debug(f"list_teams(): user_id: {user_id} team_id: {team_id} current_user: {current_user}")
    db = ad.common.get_async_db()
    is_sys_admin = await is_system_admin(current_user.user_id)

    # user_id and team_id are mutually exclusive
    if user_id and team_id:
        raise HTTPException(
            status_code=400,
            detail="Cannot specify both user_id and team_id"
        )

    # Handle single team request
    if team_id:
        try:
            team = await db.teams.find_one({"_id": ObjectId(team_id)})
        except:
            raise HTTPException(status_code=404, detail="Team not found")
            
        if not team:
            raise HTTPException(status_code=404, detail="Team not found")

        # Check permissions: system admins, team admins, and team members may fetch by id
        if not is_sys_admin:
            caller_is_member = await is_team_member(team_id, current_user.user_id)
            if not caller_is_member:
                raise HTTPException(
                    status_code=403,
                    detail="Not authorized to view this team"
                )

        ocr_catalog = await _team_ocr_catalog()
        return ListTeamsResponse(teams=[
            Team(**_team_api_payload(team, ocr_catalog))
        ], total_count=1, skip=0)

    # Handle user filter
    if user_id:
        if not is_sys_admin and user_id != current_user.user_id:
            raise HTTPException(
                status_code=403,
                detail="Not authorized to view other users' teams"
            )
        filter_user_id = user_id
    else:
        filter_user_id = None if is_sys_admin else current_user.user_id

    # Build base filters
    and_filters = []
    if filter_user_id:
        and_filters.append({"members.user_id": filter_user_id})

    # Apply team name search
    if name_search:
        if len(name_search) > limits.MAX_SEARCH_TERM_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"name_search exceeds maximum length of {limits.MAX_SEARCH_TERM_LENGTH}",
            )
        and_filters.append({"name": {"$regex": re.escape(name_search), "$options": "i"}})

    # Apply member name/email search
    if member_search:
        if len(member_search) > limits.MAX_SEARCH_TERM_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"member_search exceeds maximum length of {limits.MAX_SEARCH_TERM_LENGTH}",
            )
        escaped_member_search = re.escape(member_search)
        # Find users matching by name or email
        user_cursor = db.users.find({
            "$or": [
                {"name": {"$regex": escaped_member_search, "$options": "i"}},
                {"email": {"$regex": escaped_member_search, "$options": "i"}},
            ]
        }, {"_id": 1})
        matching_users = await user_cursor.to_list(None)
        matching_user_ids = [str(u["_id"]) for u in matching_users]
        if matching_user_ids:
            and_filters.append({"members.user_id": {"$in": matching_user_ids}})
        else:
            # No users matched; return empty result fast
            return ListTeamsResponse(teams=[], total_count=0, skip=skip)

    final_query = {"$and": and_filters} if and_filters else {}

    total_count = await db.teams.count_documents(final_query)
    cursor = db.teams.find(final_query).sort("_id", -1).skip(skip).limit(limit)
    teams = await cursor.to_list(None)

    ocr_catalog = await _team_ocr_catalog()
    ret = ListTeamsResponse(teams=[
        Team(**_team_api_payload(team, ocr_catalog)) for team in teams
    ], total_count=total_count, skip=skip)
    return ret


@teams_router.post("/v0/account/teams", response_model=Team, tags=["account/teams"])
async def create_team(
    team: TeamCreate,
    current_user: User = Depends(get_current_user)
):
    """Create a new team"""
    db = ad.common.get_async_db()

    # Check total teams limit
    total_teams = await db.teams.count_documents({})
    if total_teams >= limits.MAX_TOTAL_TEAMS:
        raise HTTPException(
            status_code=403,
            detail="System limit reached: Maximum number of teams exceeded"
        )

    # Check user's team limit
    user_teams = await db.teams.count_documents({
        "members.user_id": current_user.user_id
    })
    if user_teams >= limits.MAX_TEAMS_PER_USER:
        raise HTTPException(
            status_code=403,
            detail=f"User limit reached: Cannot be member of more than {limits.MAX_TEAMS_PER_USER} teams"
        )

    # Check for existing team with same name (case-insensitive)
    existing = await db.teams.find_one({
        "name": {"$regex": f"^{team.name}$", "$options": "i"}
    })
    
    if existing:
        raise HTTPException(
            status_code=400,
            detail=f"A team named '{team.name}' already exists"
        )

    team_type = team.type or default_team_type()
    if team_type not in allowed_team_types():
        raise HTTPException(
            status_code=400,
            detail=f"Team type '{team_type}' is not available here (allowed: {', '.join(allowed_team_types())})",
        )
    # Enterprise needs a system admin, except in AWS Marketplace mode where every team is enterprise
    if team_type == "enterprise" and not is_aws_marketplace():
        if not await is_system_admin(current_user.user_id):
            raise HTTPException(
                status_code=403,
                detail="Only system administrators can create Enterprise teams"
            )

    team_doc = {
        "name": team.name,
        "permission_groups": builtin_permission_groups_document(),
        "members": [build_member_entry(current_user.user_id, permission_group_ids=[BUILTIN_ADMIN])],
        "type": team_type,
        "experimental_features": team.experimental_features,
        "flow_log_level": team.flow_log_level,
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC)
    }
    if team.ocr_config is not None:
        try:
            team_doc["ocr_config"] = await apply_ocr_config_update(
                None, team.ocr_config
            )
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid ocr_config: {e}")
    
    result = await db.teams.insert_one(team_doc)
    team_id = str(result.inserted_id)

    # Create corresponding payments customer (and Stripe if configured)
    await sync_customer(db=db, team_id=team_id)

    ocr_catalog = await _team_ocr_catalog()
    stored = {**team_doc, "_id": result.inserted_id}
    return Team(**_team_api_payload(stored, ocr_catalog))

@teams_router.put("/v0/account/teams/{team_id}", response_model=Team, tags=["account/teams"])
async def update_team(
    team_id: str,
    team_update: TeamUpdate,
    current_user: User = Depends(get_current_user)
):
    """Update a team (account admin or team admin)"""
    logger.info(f"Updating team {team_id} with {team_update}")
    db = ad.common.get_async_db()

    team = await db.teams.find_one({"_id": ObjectId(team_id)})
    if not team:
        logger.error(f"Team not found: {team_id}")
        raise HTTPException(status_code=404, detail="Team not found")

    # Check if user has permission (account admin or team admin)
    is_sys_admin = await is_system_admin(current_user.user_id)
    caller_is_admin = await is_team_admin(team_id, current_user.user_id)
    
    if not (is_sys_admin or caller_is_admin):
        raise HTTPException(
            status_code=403,
            detail="Not authorized to update this team"
        )

    # Is the type changing?
    if team_update.type is not None and team_update.type != team["type"]:
        logger.info(f"Updating team type from {team['type']} to {team_update.type}")
        await update_team_type(
            db=db,
            team_id=team_id,
            update=team_update,
            current_user_id=current_user.user_id
        )
        # Re-fetch team after type update to get latest state
        team = await db.teams.find_one({"_id": ObjectId(team_id)})
        if not team:
            logger.error(f"Team not found after type update: {team_id}")
            raise HTTPException(status_code=404, detail="Team not found")

    update_data = {}
    if team_update.name is not None:
        update_data["name"] = team_update.name
    
    if team_update.members is not None:
        try:
            member_docs = prepare_members_for_storage(
                [m.model_dump() for m in team_update.members]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not members_include_team_admin(member_docs, team):
            logger.error(f"Team must have at least one admin: {team_update.members}")
            raise HTTPException(
                status_code=400,
                detail="Team must have at least one admin"
            )
        update_data["members"] = member_docs


    if team_update.experimental_features is not None:
        update_data["experimental_features"] = team_update.experimental_features

    if team_update.flow_log_level is not None:
        update_data["flow_log_level"] = team_update.flow_log_level

    if team_update.ocr_config is not None:
        try:
            update_data["ocr_config"] = await apply_ocr_config_update(
                team.get("ocr_config"), team_update.ocr_config
            )
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid ocr_config: {e}")

    if team_update.kb_config is not None:
        if "kept_tags" in team_update.kb_config:
            raise HTTPException(
                status_code=400,
                detail="Invalid kb_config: kept_tags are set with PUT /v0/teams/{team_id}/knowledge/kept-tags",
            )
        try:
            update_data["kb_config"] = apply_kb_config_update(team.get("kb_config"), team_update.kb_config)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid kb_config: {e}")

    if update_data:
        update_data["updated_at"] = datetime.now(UTC)
        # Use find_one_and_update instead of update_one to get the updated document atomically
        updated_team = await db.teams.find_one_and_update(
            {"_id": ObjectId(team_id)},
            {"$set": update_data},
            return_document=True  # Return the updated document
        )
        
        if not updated_team:
            logger.error(f"Team not found after update: {team_id}")
            raise HTTPException(status_code=404, detail="Team not found")
    else:
        # If no updates were needed, just return the current team
        updated_team = team

    # Another embedding model or chunking: the documents indexed with the old ones are made again
    if team_update.kb_config is not None:
        await ad.kb.reindex_stale(ad.common.get_analytiq_client(), team_id, merge_kb_config(update_data["kb_config"]))

    # Update the payments customer (and Stripe if configured)
    await sync_customer(db=db, team_id=team_id)

    ocr_catalog = await _team_ocr_catalog()
    return Team(**_team_api_payload(updated_team, ocr_catalog))

@teams_router.delete("/v0/account/teams/{team_id}", tags=["account/teams"])
async def delete_team(
    team_id: str,
    current_user: User = Depends(get_current_user)
):
    """Delete a team (account admin or team admin)"""
    # Get team and verify it exists
    db = ad.common.get_async_db()
    team = await db.teams.find_one({"_id": ObjectId(team_id)})
    if not team:
        raise HTTPException(404, "Team not found")
    
    # Check if user has permission (account admin or team admin)
    is_sys_admin = await is_system_admin(current_user.user_id)
    caller_is_admin = await is_team_admin(team_id, current_user.user_id)
    
    if not (is_sys_admin or caller_is_admin):
        raise HTTPException(
            status_code=403,
            detail="Not authorized to delete this team"
        )

    # Delete the payments customer
    await delete_payments_customer(db=db, team_id=team_id)
        
    await db.teams.delete_one({"_id": ObjectId(team_id)})
    return {"status": "success"}

# Helper function moved from teams.py to avoid circular imports
async def update_team_type(
    db, 
    team_id: str, 
    update: TeamUpdate,
    current_user_id: str = None
) -> None:
    """
    Update a team's type and handle member management.
    
    Args:
        db: MongoDB database instance
        team_id: ID of the team to update
        update: TeamUpdate model containing new type and optional members
        current_user_id: ID of the current user making the request
    """
    logger.info(f"Updating team {team_id} to type {update.type}")

    # Get the team
    team = await db.teams.find_one({"_id": ObjectId(team_id)})
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    if update.type is None:
        raise HTTPException(status_code=400, detail="New team type is required")

    if update.type not in allowed_team_types():
        raise HTTPException(
            status_code=400,
            detail=f"Team type '{update.type}' is not available here (allowed: {', '.join(allowed_team_types())})",
        )

    # Validate team type upgrade
    current_type = team["type"]
    if not validate_team_type_upgrade(current_type, update.type):
        raise HTTPException(
            status_code=400, 
            detail=f"Invalid team type upgrade. Cannot change from {current_type} to {update.type}"
        )

    # Check if user is trying to upgrade to Enterprise without system admin privileges
    if (current_type in ['individual', 'business'] and update.type == 'enterprise' and current_user_id):
        # Check if current user is a system admin
        user = await db.users.find_one({"_id": ObjectId(current_user_id)})
        if not await is_system_admin(current_user_id):
            raise HTTPException(
                status_code=403,
                detail="Only system administrators can upgrade teams to Enterprise"
            )

    # Find the first admin in the current team
    if not members_include_team_admin(team.get("members") or [], team):
        raise HTTPException(status_code=400, detail="Team must have at least one admin")

    update_data = {}

    # Validate parameters based on new type
    if update.type in ["business", "enterprise"]:
        update_data["type"] = update.type
        if update.members:
            try:
                member_docs = prepare_members_for_storage(
                    [m.model_dump() for m in update.members]
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not members_include_team_admin(member_docs, team):
                raise HTTPException(status_code=400, detail="Team must have at least one admin")
            update_data["members"] = member_docs

    # Validate individual team member count
    if update.type == "individual":
        if update.members:
            if len(update.members) > 1:
                raise HTTPException(
                    status_code=400, 
                    detail="Individual teams cannot have multiple members"
                )
            try:
                member_docs = prepare_members_for_storage(
                    [m.model_dump() for m in update.members]
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if not members_include_team_admin(member_docs, team):
                raise HTTPException(status_code=400, detail="Team must have at least one admin")
            update_data["members"] = member_docs

    # Update the team
    update_data["updated_at"] = datetime.now(UTC)
    await db.teams.update_one(
        {"_id": ObjectId(team_id)},
        {"$set": update_data}
    )
    
    logger.info(f"Updated team {team_id} to type {update.type}")

def validate_team_type_upgrade(current_type: str, new_type: str) -> bool:
    """
    Validate if the team type upgrade is allowed.
    
    Args:
        current_type: Current team type
        new_type: Desired new team type
        
    Returns:
        bool: True if upgrade is allowed, False otherwise
    """
    valid_upgrades = {
        "individual": ["business", "enterprise"],
        "business": ["enterprise"],
        "enterprise": ["enterprise"]
    }
    return new_type in valid_upgrades.get(current_type, [])
