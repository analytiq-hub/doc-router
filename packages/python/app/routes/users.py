# users.py

# Standard library imports
import logging
import re
from datetime import datetime, UTC
from typing import List, Optional

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from bson import ObjectId
from pydantic import BaseModel
from bcrypt import checkpw, hashpw, gensalt

# Local imports
import analytiq_data as ad
from app.password_policy import validate_password
from app import users, limits
from app.deployment import default_team_type
from analytiq_data.team_permissions import (
    BUILTIN_ADMIN,
    build_member_entry,
    builtin_permission_groups_document,
    member_has_admin_group,
    mongo_elem_match_team_admin,
)
from app.auth import (
    SYSTEM_ROLE_SYSADMIN,
    get_current_user,
    get_admin_user,
    is_team_admin,
    is_system_admin,
    user_document_is_sysadmin,
    users_share_team,
)
from app.models import User
from app.routes.payments import sync_customer, delete_payments_customer
from app.session_jwt import mint_session_jwt, set_session_cookie

# Configure logger
logger = logging.getLogger(__name__)

# Initialize FastAPI router
users_router = APIRouter()

# User models
class UserCreate(BaseModel):
    email: str
    name: str
    password: str

class UserUpdate(BaseModel):
    name: str | None = None
    password: str | None = None
    # Required when changing your own password (if the account already has one).
    current_password: str | None = None
    is_sysadmin: bool | None = None
    email_verified: bool | None = None
    has_seen_tour: bool | None = None

class UserResponse(BaseModel):
    id: str
    email: str
    name: str | None
    is_sysadmin: bool
    email_verified: bool | None
    created_at: datetime
    has_password: bool
    has_seen_tour: bool | None = None

class ListUsersResponse(BaseModel):
    users: List[UserResponse]
    total_count: int
    skip: int


def _user_document_to_response(user: dict) -> UserResponse:
    """Map a MongoDB user document to API response (tolerates missing/null email)."""
    email = user.get("email")
    if not email:
        logger.warning(f"User {user.get('_id')} has no email in database")
        email = ""
    return UserResponse(
        id=str(user["_id"]),
        email=email,
        name=user.get("name"),
        is_sysadmin=user_document_is_sysadmin(user),
        email_verified=user.get("email_verified"),
        created_at=user.get("created_at", datetime.now(UTC)),
        has_password=bool(user.get("password")),
        has_seen_tour=user.get("has_seen_tour"),
    )


# User endpoints
@users_router.get("/v0/account/users", response_model=ListUsersResponse, tags=["account/users"])
async def list_users(
    team_id: str | None = Query(None, description="Filter users by team ID"),
    user_id: str | None = Query(None, description="Get a specific user by ID"),
    search_name: str | None = Query(None, description="Case-insensitive search in name or email"),
    skip: int = Query(0, description="Number of users to skip"),
    limit: int = Query(10, description="Number of users to return"),
    current_user: User = Depends(get_current_user)
):
    """
    List users or get a specific user.
    - If user_id is provided, returns just that user (requires proper permissions)
    - If team_id is provided, returns users from that team
    - Otherwise returns all users (admin only)
    - user_id and team_id are mutually exclusive
    """
    logger.debug(f"list_users(): team_id: {team_id} user_id: {user_id} current_user: {current_user} skip: {skip} limit: {limit}")
    
    db = ad.common.get_async_db()
    is_sys_admin = await is_system_admin(current_user.user_id)

    # user_id and team_id are mutually exclusive
    if user_id and team_id:
        raise HTTPException(
            status_code=400,
            detail="Cannot specify both user_id and team_id"
        )

    # Build filters and compose final query at the end
    and_filters = []
    
    # Handle single user request
    if user_id:
        try:
            user = await db.users.find_one({"_id": ObjectId(user_id)})
        except:
            raise HTTPException(status_code=404, detail="User not found")
            
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        # Check permissions
        is_self = current_user.user_id == user_id
        
        if not (is_sys_admin or is_self):
            can_view = await users_share_team(current_user.user_id, user_id)
            if not can_view:
                # Team admins may view profiles of members in teams they administer
                user_teams = await db.teams.find({
                    "members.user_id": user_id
                }).to_list(None)

                for team in user_teams:
                    if await is_team_admin(str(team["_id"]), current_user.user_id):
                        can_view = True
                        break

            if not can_view:
                raise HTTPException(
                    status_code=403,
                    detail="Not authorized to view this user"
                )
                
        ret = ListUsersResponse(
            users=[_user_document_to_response(user)],
            total_count=1,
            skip=0
        )
        return ret

    # Handle team filter
    if team_id:
        team = await db.teams.find_one({"_id": ObjectId(team_id)})
        if not team:
            raise HTTPException(status_code=404, detail="Team not found")
            
        caller_is_admin = await is_team_admin(team_id, current_user.user_id)
        
        if not (is_sys_admin or caller_is_admin):
            raise HTTPException(
                status_code=403, 
                detail="Not authorized to view team users"
            )
            
        member_ids = [m["user_id"] for m in team["members"]]
        and_filters.append({"_id": {"$in": [ObjectId(uid) for uid in member_ids]}})
    elif not is_sys_admin:
        # List all users in teams the current user is an admin of
        teams = await db.teams.find(
            mongo_elem_match_team_admin(current_user.user_id)
        ).to_list(None)
        member_ids = [m["user_id"] for team in teams for m in team["members"]]
        
        # Add the current user to the list of users, if they are not already in the list
        if current_user.user_id not in member_ids:
            member_ids.append(current_user.user_id)
        
        and_filters.append({"_id": {"$in": [ObjectId(uid) for uid in member_ids]}})
    else:
        # A system admin can list all users. No need to filter by team.
        pass

    # Apply search_name filter if provided (search across entire user collection)
    if search_name:
        if len(search_name) > limits.MAX_SEARCH_TERM_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"search_name exceeds maximum length of {limits.MAX_SEARCH_TERM_LENGTH}",
            )
        escaped_search_name = re.escape(search_name)
        or_filter = {
            "$or": [
                {"name": {"$regex": escaped_search_name, "$options": "i"}},
                {"email": {"$regex": escaped_search_name, "$options": "i"}},
            ]
        }
        and_filters.append(or_filter)

    final_query = {"$and": and_filters} if and_filters else {}

    total_count = await db.users.count_documents(final_query)
    users = await db.users.find(final_query).skip(skip).limit(limit).to_list(None)

    ret = ListUsersResponse(
        users=[_user_document_to_response(user) for user in users],
        total_count=total_count,
        skip=skip
    )
    return ret

@users_router.post("/v0/account/users", response_model=UserResponse, tags=["account/users"])
async def create_user(
    user: UserCreate,
    current_user: User = Depends(get_admin_user)
):
    """Create a new user (admin only)"""
    db = ad.common.get_async_db()
    # Check total users limit
    total_users = await db.users.count_documents({})
    if total_users >= limits.MAX_TOTAL_USERS:
        raise HTTPException(
            status_code=403,
            detail="System limit reached: Maximum number of users exceeded"
        )

    # Check if email already exists
    if await db.users.find_one({"email": user.email}):
        raise HTTPException(
            status_code=400,
            detail="Email already registered"
        )

    # Check if a team exists with same name as the user email
    existing_team = await db.teams.find_one({"name": user.email})
    if existing_team:
        raise HTTPException(
            status_code=400,
            detail=f"A team with the same name as the user email ({user.email}) already exists"
        )
    
    validate_password(user.password)
    hashed_password = hashpw(user.password.encode(), gensalt(12))
    
    user_doc = {
        "email": user.email,
        "name": user.name,
        "password": hashed_password.decode(),
        "email_verified": True,
        "created_at": datetime.now(UTC),
        "has_seen_tour": False,
    }

    result = await db.users.insert_one(user_doc)
    stored = await db.users.find_one({"_id": result.inserted_id})
    logger.info(f"Created new user {user.email} with id {result.inserted_id}")
    
    # Create default individual team for new user
    user_id = str(result.inserted_id)
    result = await db.teams.insert_one({
        "name": user.email,
        "permission_groups": builtin_permission_groups_document(),
        "members": [build_member_entry(user_id, permission_group_ids=[BUILTIN_ADMIN])],
        "type": default_team_type(),
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC)
    })

    team_id = str(result.inserted_id)
    logger.info(f"Created new team {user.email} with id {team_id}")

    # Sync the team (local and Stripe if configured)
    await sync_customer(db=db, team_id=team_id)
    
    return _user_document_to_response(stored)

@users_router.put("/v0/account/users/{user_id}", response_model=UserResponse, tags=["account/users"])
async def update_user(
    user_id: str,
    user: UserUpdate,
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user)
):
    """Update a user's details (admin or self).

    A password change sets ``password_changed_at``, which ends every session issued before it
    (``app/auth.py``). Changing your own password requires ``current_password`` when the account
    already has one; the caller's browser session gets a fresh cookie so it stays signed in.
    """
    db = ad.common.get_async_db()
    # Check if user has permission (admin or self)
    is_sys_admin = await is_system_admin(current_user.user_id)
    is_self = current_user.user_id == user_id
    
    if not (is_sys_admin or is_self):
        raise HTTPException(
            status_code=403,
            detail="Not authorized to update this user"
        )

    password_changed = user.password is not None
    if password_changed:
        validate_password(user.password)
    if password_changed and is_self:
        await verify_current_password(db, user_id, user.current_password)
    
    # For self-updates, only allow name changes
    update_data = {}
    if is_self and not is_sys_admin:
        if user.name is not None:
            update_data["name"] = user.name
        if user.password is not None:
            update_data["password"] = hashpw(user.password.encode(), gensalt(12)).decode()
            update_data["password_changed_at"] = datetime.now(UTC)
        if user.has_seen_tour is not None:
            update_data["has_seen_tour"] = user.has_seen_tour
    else:
        payload = user.model_dump(exclude_none=True, exclude={"current_password"})
        sysadmin_change = payload.pop("is_sysadmin", None)
        update_data = payload
        if "password" in update_data:
            update_data["password"] = hashpw(update_data["password"].encode(), gensalt(12)).decode()
            update_data["password_changed_at"] = datetime.now(UTC)

        mongo_update: dict = {}
        if update_data:
            mongo_update["$set"] = update_data
        if sysadmin_change is not None:
            target_user = await db.users.find_one({"_id": ObjectId(user_id)})
            if sysadmin_change:
                if not mongo_update.get("$set"):
                    mongo_update["$set"] = {}
                mongo_update["$set"]["system_role"] = SYSTEM_ROLE_SYSADMIN
            else:
                sysadmin_count = await db.users.count_documents({"system_role": SYSTEM_ROLE_SYSADMIN})
                if (
                    sysadmin_count == 1
                    and target_user
                    and user_document_is_sysadmin(target_user)
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="Cannot remove sysadmin from the last platform admin user",
                    )
                if not mongo_update.get("$unset"):
                    mongo_update["$unset"] = {}
                mongo_update["$unset"]["system_role"] = ""
            if not mongo_update.get("$unset"):
                mongo_update["$unset"] = {}
            mongo_update["$unset"]["role"] = ""

        if not mongo_update:
            raise HTTPException(
                status_code=400,
                detail="No valid update data provided",
            )

        result = await db.users.find_one_and_update(
            {"_id": ObjectId(user_id)},
            mongo_update,
            return_document=True,
        )
        if not result:
            raise HTTPException(status_code=404, detail="User not found")
        if password_changed:
            await _finish_bootstrap_password_change(db, user_id)
        _refresh_own_session_after_password_change(request, response, current_user, result, is_self and password_changed)
        return _user_document_to_response(result)

    if not update_data:
        raise HTTPException(
            status_code=400,
            detail="No valid update data provided"
        )

    result = await db.users.find_one_and_update(
        {"_id": ObjectId(user_id)},
        {"$set": update_data},
        return_document=True
    )
    
    if not result:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )

    if password_changed:
        await _finish_bootstrap_password_change(db, user_id)
    _refresh_own_session_after_password_change(request, response, current_user, result, password_changed)
    return _user_document_to_response(result)


async def _finish_bootstrap_password_change(db, user_id: str) -> None:
    """The first password change of an account still on its bootstrap password (Phase 1b).

    Clears ``password_change_required`` and deletes the user's API tokens: anyone who signed in
    with the bootstrap password (on the AMI, the EC2 instance ID, visible to everyone in the buyer's
    AWS account) could have created one, and tokens outlive the session revocation a password
    change does. Later password changes leave tokens alone.
    """
    cleared = await db.users.update_one(
        {"_id": ObjectId(user_id), "password_change_required": True},
        {"$unset": {"password_change_required": ""}},
    )
    if not cleared.modified_count:
        return
    revoked = await db.access_tokens.delete_many({"user_id": user_id})
    logger.info(
        f"Bootstrap password replaced for user {user_id}: cleared password_change_required, "
        f"revoked {revoked.deleted_count} API token(s)"
    )


async def verify_current_password(db, user_id: str, current_password: str | None) -> None:
    """Changing your own password: prove you know the one it replaces (if there is one)."""
    existing = await db.users.find_one({"_id": ObjectId(user_id)}, projection={"password": 1})
    stored = (existing or {}).get("password")
    if not stored:
        return  # e.g. an OAuth-only account setting its first password
    if isinstance(stored, str):
        stored = stored.encode("utf-8")
    if not current_password or not checkpw(current_password.encode("utf-8"), stored):
        raise HTTPException(status_code=400, detail="The current password is wrong")


def _refresh_own_session_after_password_change(
    request: Request, response: Response, current_user: User, user_doc: dict, changed_own: bool
) -> None:
    """The password change revoked older sessions; keep the changer's browser signed in."""
    if not changed_own or current_user.token_type != "jwt":
        return
    token = mint_session_jwt(
        user_id=str(user_doc["_id"]),
        user_name=user_doc.get("name") or current_user.user_name,
        email=user_doc.get("email") or "",
    )
    set_session_cookie(response, request, token)

@users_router.delete("/v0/account/users/{user_id}", tags=["account/users"])
async def delete_user(
    user_id: str,
    current_user: User = Depends(get_current_user)
):
    """Delete a user (admin or self)"""
    db = ad.common.get_async_db()

    # Check if user has permission (admin or self)
    is_sys_admin = await is_system_admin(current_user.user_id)
    is_self = current_user.user_id == user_id
    
    if not (is_sys_admin or is_self):
        raise HTTPException(
            status_code=403,
            detail="Not authorized to delete this user"
        )

    # Is the user an admin of any team?
    teams = await db.teams.find({"members.user_id": user_id}).to_list(None)
    if teams:
        for team in teams:
            # Is this a single-user team?
            members = team["members"]
            if len(members) == 1:
                logger.info(f"Deleting single-user team {team['_id']}")
                # Delete the team
                await db.teams.delete_one({"_id": team["_id"]})
                await delete_payments_customer(db, team_id=team["_id"])
                continue
            
            # Is this the last admin of the team?
            admin_count = 0
            is_team_admin = False
            for member in members:
                if member_has_admin_group(member):
                    admin_count += 1
                    if member["user_id"] == user_id:
                        is_team_admin = True
            if is_team_admin and admin_count == 1:
                raise HTTPException(
                    status_code=400,
                    detail="User is the last admin of a team and cannot be deleted"
                )
            
            # Remove the user from the team
            logger.info(f"Removing user {user_id} from team {team['_id']}")
            await db.teams.update_one(
                {"_id": team["_id"]},
                {"$pull": {"members": {"user_id": user_id}}}
            )

            # Update the payments customer (and Stripe if configured)
            await sync_customer(db=db, team_id=team["_id"])
    
    # Don't allow deleting the last admin user
    target_user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not target_user:
        raise HTTPException(
            status_code=404,
            detail="User not found"
        )
    
    if user_document_is_sysadmin(target_user):
        sysadmin_count = await db.users.count_documents({"system_role": SYSTEM_ROLE_SYSADMIN})
        if sysadmin_count == 1:
            raise HTTPException(
                status_code=400,
                detail="Cannot delete the last system admin user",
            )
    
    try:
        await users.delete_user(db, user_id)
        return {"message": "User and related data deleted successfully"}
    except Exception as e:
        logger.error(f"Error deleting user {user_id}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="Failed to delete user and related data"
        )
