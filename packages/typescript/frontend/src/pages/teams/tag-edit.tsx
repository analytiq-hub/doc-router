'use client';

import { useParams, useRouter } from '@/utils/appRouter';
import TagCreate from '@/components/TagCreate';
import { useTeamCapabilityRouteGuard } from '@/hooks/useTeamPermissions';
import { CAP_CONFIG_WRITE } from '@/utils/teamCapabilities';

export default function TagEditPage() {
  const { teamId: routeTeamId, tagId } = useParams();
  const router = useRouter();
  const teamId = routeTeamId as string;
  const { blocked, loading } = useTeamCapabilityRouteGuard(
    `/teams/${teamId}/tags`,
    teamId,
    CAP_CONFIG_WRITE,
  );

  if (loading || blocked) {
    return null;
  }

  return (
    <div className="p-4 max-w-4xl mx-auto">
      <button
        type="button"
        onClick={() => router.push(`/teams/${teamId}/tags`)}
        className="mb-4 px-4 py-2 bg-gray-200 text-gray-700 rounded hover:bg-gray-300"
      >
        ← Back to Tags
      </button>

      <TagCreate teamId={teamId} tagId={tagId as string} />
    </div>
  );
}
