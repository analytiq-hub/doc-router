"""FastAPI dependencies for team capabilities."""

from __future__ import annotations

from typing import Callable

from fastapi import Depends, HTTPException

import analytiq_data as ad
from analytiq_data.team_permissions import (
    CAPABILITY_CONFIG_READ,
    CAPABILITY_CONFIG_WRITE,
    CAPABILITY_DOCUMENTS_READ,
    CAPABILITY_DOCUMENTS_WRITE,
    CAPABILITY_TEAM_ADMIN,
    CAPABILITY_RUNS_EXECUTE,
    load_team_member_context,
)
from app.auth import get_current_user, is_system_admin
from app.models import User


async def require_team_capability(
    team_id: str,
    capability: str,
    current_user: User,
) -> User:
    if await is_system_admin(current_user.user_id):
        return current_user
    db = ad.common.get_async_db()
    ctx = await load_team_member_context(db, team_id, current_user.user_id)
    if ctx is None:
        raise HTTPException(status_code=403, detail="You are not a member of this team")
    if capability not in ctx.capabilities:
        raise HTTPException(
            status_code=403,
            detail=f"Missing required permission: {capability}",
        )
    return current_user


def team_capability_dependency(capability: str) -> Callable:
    async def _dependency(
        team_id: str,
        current_user: User = Depends(get_current_user),
    ) -> User:
        return await require_team_capability(team_id, capability, current_user)

    return _dependency


require_team_documents_read = team_capability_dependency(CAPABILITY_DOCUMENTS_READ)
require_team_documents_write = team_capability_dependency(CAPABILITY_DOCUMENTS_WRITE)
require_team_runs_execute = team_capability_dependency(CAPABILITY_RUNS_EXECUTE)
require_team_config_read = team_capability_dependency(CAPABILITY_CONFIG_READ)
require_team_config_write = team_capability_dependency(CAPABILITY_CONFIG_WRITE)
require_team_admin_capability = team_capability_dependency(CAPABILITY_TEAM_ADMIN)


async def require_team_admin_or_sysadmin(
    team_id: str,
    current_user: User,
) -> User:
    """Team admin capability, or platform sysadmin (support read access to billing/usage)."""
    if await is_system_admin(current_user.user_id):
        return current_user
    return await require_team_capability(team_id, CAPABILITY_TEAM_ADMIN, current_user)


def team_admin_or_sysadmin_dependency() -> Callable:
    async def _dependency(
        team_id: str,
        current_user: User = Depends(get_current_user),
    ) -> User:
        return await require_team_admin_or_sysadmin(team_id, current_user)

    return _dependency


require_team_billing_read = team_admin_or_sysadmin_dependency()


async def get_team_user(
    team_id: str,
    current_user: User = Depends(get_current_user),
) -> User:
    """Team membership, or platform sysadmin (support access without membership)."""
    if await is_system_admin(current_user.user_id):
        return current_user
    db = ad.common.get_async_db()
    ctx = await load_team_member_context(db, team_id, current_user.user_id)
    if ctx is None:
        raise HTTPException(status_code=403, detail="You are not a member of this team")
    return current_user
