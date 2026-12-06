import { apiClient } from '@/utils/api';

export type OrgPermissionsMeResponse = {
  capabilities: string[];
  permission_group_ids: string[];
  persona: string | null;
};

const inFlight = new Map<string, Promise<OrgPermissionsMeResponse>>();

/** GET /v0/orgs/{id}/permissions/me — deduped in-flight requests per org + user (cookie auth). */
export function fetchOrgPermissionsMe(
  organizationId: string,
  userId: string,
): Promise<OrgPermissionsMeResponse> {
  const key = `${organizationId}:${userId}`;
  let pending = inFlight.get(key);
  if (!pending) {
    pending = apiClient
      .get<OrgPermissionsMeResponse>(`/v0/orgs/${organizationId}/permissions/me`)
      .then((res) => res.data)
      .finally(() => {
        inFlight.delete(key);
      });
    inFlight.set(key, pending);
  }
  return pending;
}
