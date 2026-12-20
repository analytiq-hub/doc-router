'use client';

import DocumentUpload from '@/components/DocumentUpload';
import { useTeamCapability, useTeamCapabilityRouteGuard } from '@/hooks/useTeamPermissions';
import { CAP_DOCUMENTS_WRITE } from '@/utils/teamCapabilities';

export default function UploadPageClient({ teamId }: { teamId: string }) {
  const redirectPath = `/teams/${teamId}/docs`;
  const { hasCapability: canUpload, loading } = useTeamCapability(
    teamId,
    CAP_DOCUMENTS_WRITE,
  );
  useTeamCapabilityRouteGuard(redirectPath, teamId, CAP_DOCUMENTS_WRITE);

  if (loading) {
    return null;
  }
  if (!canUpload) {
    return null;
  }
  return <DocumentUpload teamId={teamId} />;
}
