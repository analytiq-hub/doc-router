import { useAppSession } from '@/contexts/AppSessionContext';
import { Team } from '@/types/teams';
import { AppSession } from '@/types/AppSession';
import { userHasTeamAdminGroup } from '@/utils/teamPermissionGroups';
import { CAP_TEAM_ADMIN, hasTeamCapability } from '@/utils/teamCapabilities';

/** Platform sysadmin (not team Admin permission group). */
export function isSysAdmin(session: AppSession | null): boolean {
  return session?.user?.isSysadmin === true;
}

/** @deprecated Use isSysAdmin; allowedRoles `admin` means platform sysadmin. */
export function useRole() {
  const { session } = useAppSession();
  return { isSysadmin: isSysAdmin(session) };
}

/** Team Admin built-in permission group for the current user. */
export function isTeamAdmin(team: Team, session: AppSession | null): boolean {
  if (!session?.user?.id) return false;
  return userHasTeamAdminGroup(team, session.user.id);
}

/** Prefer effective capabilities from `permissions/me` when available. */
export function hasTeamAdminCapability(capabilities: readonly string[] | null | undefined): boolean {
  return hasTeamCapability(capabilities, CAP_TEAM_ADMIN);
}
