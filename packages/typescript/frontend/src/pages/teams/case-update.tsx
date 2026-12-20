'use client';

import { useParams, useRouter } from '@/utils/appRouter';
import CaseCreate from '@/components/CaseCreate';
import { useTeamCapabilityRouteGuard } from '@/hooks/useTeamPermissions';
import { CAP_DOCUMENTS_WRITE } from '@/utils/teamCapabilities';

export default function CaseUpdatePage() {
  const { teamId: routeTeamId, caseId } = useParams();
  const router = useRouter();
  const teamId = routeTeamId as string;
  const listPath = `/teams/${teamId}/cases/${encodeURIComponent(String(caseId))}`;
  const { blocked, loading } = useTeamCapabilityRouteGuard(
    listPath,
    teamId,
    CAP_DOCUMENTS_WRITE,
  );

  if (loading || blocked) {
    return null;
  }

  return (
    <div className="p-4 max-w-4xl mx-auto">
      <button
        type="button"
        onClick={() => router.push(listPath)}
        className="mb-4 px-4 py-2 bg-gray-200 text-gray-700 rounded hover:bg-gray-300"
      >
        ← Back to case
      </button>
      <CaseCreate teamId={teamId} caseId={caseId as string} />
    </div>
  );
}