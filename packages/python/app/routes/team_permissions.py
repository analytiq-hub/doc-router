"""Team-scoped permission introspection for the current member."""

from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel

import analytiq_data as ad
from analytiq_data.team_permissions import (
    ALL_CAPABILITIES,
    display_persona_from_group_ids,
    resolve_member_group_ids,
)
from app.auth import is_system_admin
from app.team_auth import get_team_user
from app.models import User

team_permissions_router = APIRouter(tags=["permissions"])


class MemberPermissionsResponse(BaseModel):
    capabilities: List[str]
    permission_group_ids: List[str]
    persona: str | None = None


@team_permissions_router.get(
    "/v0/teams/{team_id}/permissions/me",
    response_model=MemberPermissionsResponse,
)
async def get_my_team_permissions(
    team_id: str,
    current_user: User = Depends(get_team_user),
):
    db = ad.common.get_async_db()
    ctx = await ad.team_permissions.load_team_member_context(
        db, team_id, current_user.user_id
    )
    if ctx is None:
        if await is_system_admin(current_user.user_id):
            return MemberPermissionsResponse(
                capabilities=sorted(ALL_CAPABILITIES),
                permission_group_ids=[],
                persona=None,
            )
        return MemberPermissionsResponse(capabilities=[], permission_group_ids=[], persona=None)
    group_ids = resolve_member_group_ids(ctx.member)
    return MemberPermissionsResponse(
        capabilities=sorted(ctx.capabilities),
        permission_group_ids=group_ids,
        persona=display_persona_from_group_ids(group_ids),
    )
