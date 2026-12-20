'use client';

import { useParams, useRouter } from '@/utils/appRouter';
import FormCreate from '@/components/FormCreate';
import { useTeamCapabilityRouteGuard } from '@/hooks/useTeamPermissions';
import { CAP_CONFIG_WRITE } from '@/utils/teamCapabilities';

export default function FormEditPage() {
  const { teamId: routeTeamId, formId } = useParams();
  const router = useRouter();
  const teamId = routeTeamId as string;
  const { blocked, loading } = useTeamCapabilityRouteGuard(
    `/teams/${teamId}/forms`,
    teamId,
    CAP_CONFIG_WRITE,
  );

  if (loading || blocked) {
    return null;
  }

  return (
    <div className="p-4 max-w-[min(100%,72rem)] mx-auto w-full">
      <button
        type="button"
        onClick={() => router.push(`/teams/${teamId}/forms`)}
        className="mb-4 px-4 py-2 bg-gray-200 text-gray-700 rounded hover:bg-gray-300"
      >
        ← Back to Forms
      </button>

      <FormCreate teamId={teamId} formId={formId as string} />
    </div>
  );
}
