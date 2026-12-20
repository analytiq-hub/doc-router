import { useCallback, useEffect, useState } from 'react';
import { useRouter } from '@/utils/appRouter';
import { useAppSession } from '@/contexts/AppSessionContext';
import { AppSession } from '@/types/AppSession';
import { fetchTeamPermissionsMe } from '@/utils/teamPermissionsMe';
import { hasTeamCapability, TeamCapability } from '@/utils/teamCapabilities';

export type TeamPermissionsState = {
  capabilities: string[];
  permissionGroupIds: string[];
  persona: string | null;
  /** True while waiting for session token or permissions/me for this team. */
  loading: boolean;
  /** True when capabilities reflect the current teamId (safe to gate UI). */
  ready: boolean;
  hasCapability: (capability: TeamCapability) => boolean;
};

const emptyPermissions = (): Omit<TeamPermissionsState, 'hasCapability'> => ({
  capabilities: [],
  permissionGroupIds: [],
  persona: null,
  loading: true,
  ready: false,
});

/**
 * Effective team capabilities for the current user (GET .../permissions/me), scoped to teamId.
 */
export function useTeamPermissions(teamId: string | undefined): TeamPermissionsState {
  const { session, status } = useAppSession();
  const [capabilities, setCapabilities] = useState<string[]>([]);
  const [permissionGroupIds, setPermissionGroupIds] = useState<string[]>([]);
  const [persona, setPersona] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [resolvedTeamId, setResolvedTeamId] = useState<string | null>(null);

  useEffect(() => {
    if (!teamId) {
      setCapabilities([]);
      setPermissionGroupIds([]);
      setPersona(null);
      setResolvedTeamId(null);
      setLoading(false);
      return;
    }
    if (status === 'loading') {
      return;
    }

    const appSession = session as AppSession | null;
    if (!appSession?.user?.id) {
      setCapabilities([]);
      setPermissionGroupIds([]);
      setPersona(null);
      setResolvedTeamId(null);
      setLoading(true);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setCapabilities([]);
    setPermissionGroupIds([]);
    setPersona(null);
    setResolvedTeamId(null);

    void (async () => {
      try {
        const data = await fetchTeamPermissionsMe(teamId, appSession.user.id);
        if (cancelled) return;
        setCapabilities(data.capabilities ?? []);
        setPermissionGroupIds(data.permission_group_ids ?? []);
        setPersona(data.persona ?? null);
        setResolvedTeamId(teamId);
      } catch (error) {
        console.error('Failed to load team permissions:', error);
        if (cancelled) return;
        setCapabilities([]);
        setPermissionGroupIds([]);
        setPersona(null);
        setResolvedTeamId(teamId);
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [teamId, session, status]);

  const ready = Boolean(teamId) && resolvedTeamId === teamId && !loading;

  const hasCapability = useCallback(
    (capability: TeamCapability) => ready && hasTeamCapability(capabilities, capability),
    [ready, capabilities],
  );

  return {
    capabilities,
    permissionGroupIds,
    persona,
    loading: Boolean(teamId) && !ready,
    ready,
    hasCapability,
  };
}

export type TeamCapabilityCheck = Omit<TeamPermissionsState, 'hasCapability'> & {
  /** Whether the user has this capability for the team (false while loading). */
  hasCapability: boolean;
};

/** Single capability check; prefer useTeamPermissions when checking multiple caps on one screen. */
export function useTeamCapability(
  teamId: string | undefined,
  capability: TeamCapability,
): TeamCapabilityCheck {
  const permissions = useTeamPermissions(teamId);
  return {
    capabilities: permissions.capabilities,
    permissionGroupIds: permissions.permissionGroupIds,
    persona: permissions.persona,
    loading: permissions.loading,
    ready: permissions.ready,
    hasCapability: permissions.hasCapability(capability),
  };
}

/** Redirect away from a route when the user lacks the given capability. */
export function useTeamCapabilityRouteGuard(
  redirectPath: string,
  teamId: string | undefined,
  capability: TeamCapability,
  enabled = true,
) {
  const router = useRouter();
  const { hasCapability, loading } = useTeamCapability(teamId, capability);

  useEffect(() => {
    if (!enabled) return;
    if (!loading && !hasCapability) {
      router.replace(redirectPath);
    }
  }, [enabled, loading, hasCapability, redirectPath, router]);

  return { hasCapability, loading, blocked: !loading && !hasCapability };
}

/** Redirect off a guarded tab query value when the user lacks the given capability. */
export function useTeamCapabilityTabGuard(
  teamId: string,
  tab: string,
  guardedTab: string,
  redirectPath: string,
  capability: TeamCapability,
) {
  const router = useRouter();
  const { hasCapability, loading } = useTeamCapability(teamId, capability);

  useEffect(() => {
    if (!loading && tab === guardedTab && !hasCapability) {
      router.replace(redirectPath);
    }
  }, [loading, tab, guardedTab, hasCapability, redirectPath, router]);

  return { hasCapability, loading };
}
