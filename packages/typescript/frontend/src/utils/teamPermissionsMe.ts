import { apiClient } from '@/utils/api';

export type TeamPermissionsMeResponse = {
  capabilities: string[];
  permission_group_ids: string[];
  persona: string | null;
};

const inFlight = new Map<string, Promise<TeamPermissionsMeResponse>>();

/** GET /v0/teams/{id}/permissions/me — deduped in-flight requests per team + user (cookie auth). */
export function fetchTeamPermissionsMe(
  teamId: string,
  userId: string,
): Promise<TeamPermissionsMeResponse> {
  const key = `${teamId}:${userId}`;
  let pending = inFlight.get(key);
  if (!pending) {
    pending = apiClient
      .get<TeamPermissionsMeResponse>(`/v0/teams/${teamId}/permissions/me`)
      .then((res) => res.data)
      .finally(() => {
        inFlight.delete(key);
      });
    inFlight.set(key, pending);
  }
  return pending;
}
