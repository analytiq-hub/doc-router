# token.py

# Standard library imports
import secrets
import logging
from datetime import datetime, UTC
from typing import Optional

# Third-party imports
from fastapi import APIRouter, Depends, HTTPException, Query
from bson import ObjectId
from pydantic import BaseModel

# Local imports
import analytiq_data as ad
from app.auth import (
    get_current_user,
    get_admin_user,
    get_team_id_from_token,
    is_team_admin,
    is_system_admin,
)
from app.team_auth import get_team_user
from app.models import User

# Configure logger
logger = logging.getLogger(__name__)

# Initialize FastAPI router
token_router = APIRouter()

class AccessToken(BaseModel):
    id: str
    user_id: str
    team_id: Optional[str] = None
    name: str
    token: str
    created_at: datetime
    lifetime: int
    # Set when a team admin lists every member's tokens (``all_members=true``).
    user_email: Optional[str] = None
    user_name: Optional[str] = None

class ListAccessTokensResponse(BaseModel):
    access_tokens: list[AccessToken]

class CreateAccessTokenRequest(BaseModel):
    name: str
    lifetime: int

# Team-level access tokens
@token_router.post("/v0/teams/{team_id}/access_tokens", response_model=AccessToken, tags=["access_tokens"])
async def create_team_token(
    team_id: str,
    request: CreateAccessTokenRequest,
    current_user: User = Depends(get_team_user),
):
    """Create a team-level API token"""
    db = ad.common.get_async_db()
    
    # Generate a globally unique token
    max_attempts = 10
    for attempt in range(max_attempts):
        token = f"doc_team_{secrets.token_urlsafe(32)}"
        fingerprint = ad.crypto.fingerprint_secret(token)

        # Check if token already exists (lookup by deterministic fingerprint;
        # stored ciphertext uses a random IV).
        existing_token = await db.access_tokens.find_one({"fingerprint": fingerprint})
        if not existing_token:
            break
    else:
        raise HTTPException(status_code=500, detail="Failed to generate unique token after multiple attempts")

    new_token = {
        "user_id": current_user.user_id,
        "team_id": team_id,
        "name": request.name,
        "token": ad.crypto.encrypt_secret(token),
        "fingerprint": fingerprint,
        "created_at": datetime.now(UTC),
        "lifetime": request.lifetime
    }
    try:
        result = await db.access_tokens.insert_one(new_token)
    except Exception as e:
        # Handle potential duplicate key error from database unique constraint
        if "duplicate key" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(status_code=500, detail="Token collision detected. Please try again.")
        raise

    new_token["token"] = token  # Return plaintext token to user
    new_token["id"] = str(result.inserted_id)
    return new_token

async def _can_manage_team_tokens(team_id: str, user_id: str) -> bool:
    """Team admins manage every member's tokens in their team; sysadmins manage any."""
    return await is_system_admin(user_id) or await is_team_admin(team_id, user_id)


@token_router.get("/v0/teams/{team_id}/access_tokens", response_model=ListAccessTokensResponse, tags=["access_tokens"])
async def list_team_tokens(
    team_id: str,
    all_members: bool = Query(False, description="Team admins: list every member's tokens in this team"),
    current_user: User = Depends(get_team_user),
):
    """List team-level API tokens: your own, or (team admins, ``all_members``) everyone's."""
    db = ad.common.get_async_db()
    query: dict = {"team_id": team_id}
    if all_members:
        if not await _can_manage_team_tokens(team_id, current_user.user_id):
            raise HTTPException(status_code=403, detail="Only team admins can list members' tokens")
    else:
        query["user_id"] = current_user.user_id
    tokens = await db.access_tokens.find(query).to_list(length=None)
    owners: dict[str, dict] = {}
    if all_members:
        owner_ids = list({ObjectId(t["user_id"]) for t in tokens if ObjectId.is_valid(t.get("user_id", ""))})
        async for u in db.users.find({"_id": {"$in": owner_ids}}, projection={"email": 1, "name": 1}):
            owners[str(u["_id"])] = u
    ret = []
    for token in tokens:
        # Decrypt token to get preview (first 10 chars) for display
        token_preview = ""
        try:
            decrypted_token = ad.crypto.decrypt_secret(token["token"])
            token_preview = decrypted_token[:10] if len(decrypted_token) >= 10 else ""
        except Exception as e:
            logger.warning(f"Failed to decrypt token for preview: {e}")
            token_preview = ""
        
        ret.append({
            "id": str(token["_id"]),
            "user_id": token["user_id"],
            "team_id": token["team_id"],
            "name": token["name"],
            "token": token_preview,  # Return preview in token field
            "created_at": token["created_at"],
            "lifetime": token["lifetime"],
            "user_email": owners.get(token["user_id"], {}).get("email") if all_members else None,
            "user_name": owners.get(token["user_id"], {}).get("name") if all_members else None,
        })
    return ListAccessTokensResponse(access_tokens=ret)

@token_router.delete("/v0/teams/{team_id}/access_tokens/{token_id}", tags=["access_tokens"])
async def delete_team_token(
    team_id: str,
    token_id: str,
    current_user: User = Depends(get_team_user),
):
    """Delete a team-level API token: your own, or (team admins) any member's."""
    db = ad.common.get_async_db()
    if not ObjectId.is_valid(token_id):
        raise HTTPException(status_code=404, detail="Token not found")
    query: dict = {"_id": ObjectId(token_id), "team_id": team_id}
    if not await _can_manage_team_tokens(team_id, current_user.user_id):
        query["user_id"] = current_user.user_id
    result = await db.access_tokens.delete_one(query)
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Token not found")
    return {"message": "Token deleted successfully"}

# Account-level access tokens
@token_router.post("/v0/account/access_tokens", response_model=AccessToken, tags=["account/access_tokens"])
async def create_account_token(
    request: CreateAccessTokenRequest,
    current_user: User = Depends(get_admin_user)
):
    """Create an account-level API token (sysadmins only; others use team tokens)."""
    logger.debug(f"Creating account token for user: {current_user} request: {request}")
    db = ad.common.get_async_db()

    # Generate a globally unique token
    max_attempts = 10
    for attempt in range(max_attempts):
        token = f"acc_{secrets.token_urlsafe(32)}"
        fingerprint = ad.crypto.fingerprint_secret(token)

        # Check if token already exists (lookup by deterministic fingerprint;
        # stored ciphertext uses a random IV).
        existing_token = await db.access_tokens.find_one({"fingerprint": fingerprint})
        if not existing_token:
            break
    else:
        raise HTTPException(status_code=500, detail="Failed to generate unique token after multiple attempts")

    new_token = {
        "user_id": current_user.user_id,
        "team_id": None,  # Explicitly set to None for account-level tokens
        "name": request.name,
        "token": ad.crypto.encrypt_secret(token),
        "fingerprint": fingerprint,
        "created_at": datetime.now(UTC),
        "lifetime": request.lifetime
    }
    try:
        result = await db.access_tokens.insert_one(new_token)
    except Exception as e:
        # Handle potential duplicate key error from database unique constraint
        if "duplicate key" in str(e).lower() or "duplicate" in str(e).lower():
            raise HTTPException(status_code=500, detail="Token collision detected. Please try again.")
        raise

    new_token["token"] = token  # Return plaintext token to user
    new_token["id"] = str(result.inserted_id)
    return new_token

@token_router.get("/v0/account/access_tokens", response_model=ListAccessTokensResponse, tags=["account/access_tokens"])
async def list_account_tokens(
    current_user: User = Depends(get_current_user)
):
    """List account-level API tokens"""
    db = ad.common.get_async_db()
    
    cursor = db.access_tokens.find({
        "user_id": current_user.user_id,
        "team_id": None  # Only get account-level tokens
    })
    tokens = await cursor.to_list(length=None)
    ret = []
    for token in tokens:
        # Decrypt token to get preview (first 10 chars)
        token_preview = ""
        try:
            decrypted_token = ad.crypto.decrypt_secret(token["token"])
            token_preview = decrypted_token[:10] if len(decrypted_token) >= 10 else ""
        except Exception as e:
            logger.warning(f"Failed to decrypt token for preview: {e}")
            token_preview = ""
        
        ret.append({
            "id": str(token["_id"]),
            "user_id": token["user_id"],
            "team_id": None,
            "name": token["name"],
            "token": token_preview,  # Return preview in token field
            "created_at": token["created_at"],
            "lifetime": token["lifetime"]
        })
    return ListAccessTokensResponse(access_tokens=ret)

@token_router.delete("/v0/account/access_tokens/{token_id}", tags=["account/access_tokens"])
async def delete_account_token(
    token_id: str,
    current_user: User = Depends(get_current_user)
):
    """Delete an account-level API token"""
    db = ad.common.get_async_db()
    
    result = await db.access_tokens.delete_one({
        "_id": ObjectId(token_id),
        "user_id": current_user.user_id,
        "team_id": None  # Only delete account-level tokens
    })
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Token not found")
    return {"message": "Token deleted successfully"}

@token_router.get("/v0/account/token/team", tags=["account/auth"])
async def get_team_from_token(
    token: str = Query(..., description="The API token to resolve to team ID")
):
    """
    Get the team information associated with an API token.

    Returns the team ID, name, and type for team-specific tokens,
    or null values for account-level tokens.
    """
    try:
        team_id = await get_team_id_from_token(token)

        # If it's an account-level token (no team_id), return null values
        if team_id is None:
            return {
                "team_id": None,
                "team_name": None,
                "team_type": None
            }

        # Fetch team details
        db = ad.common.get_async_db()
        team = await db.teams.find_one({"_id": ObjectId(team_id)})

        if not team:
            # Token references a team that no longer exists
            return {
                "team_id": team_id,
                "team_name": None,
                "team_type": None
            }

        return {
            "team_id": team_id,
            "team_name": team.get("name"),
            "team_type": team.get("type")
        }
    except HTTPException as e:
        raise HTTPException(status_code=401, detail="Invalid token")
