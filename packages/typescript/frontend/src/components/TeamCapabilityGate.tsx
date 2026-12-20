'use client';

import { ReactNode } from 'react';
import { useTeamCapability } from '@/hooks/useTeamPermissions';
import { TeamCapability } from '@/utils/teamCapabilities';
import { useAppSession } from '@/contexts/AppSessionContext';
import { isSysAdmin } from '@/utils/roles';

type TeamCapabilityGateProps = {
  teamId: string;
  capability: TeamCapability;
  children: ReactNode;
  /** When true, platform sysadmins see content without the capability (settings/support only). */
  allowSysadmin?: boolean;
  fallback?: ReactNode;
};

export function TeamCapabilityGate({
  teamId,
  capability,
  children,
  allowSysadmin = false,
  fallback = null,
}: TeamCapabilityGateProps) {
  const { session } = useAppSession();
  const { hasCapability, loading } = useTeamCapability(teamId, capability);

  if (loading) {
    return null;
  }
  if (allowSysadmin && isSysAdmin(session)) {
    return <>{children}</>;
  }
  if (hasCapability) {
    return <>{children}</>;
  }
  return <>{fallback}</>;
}
