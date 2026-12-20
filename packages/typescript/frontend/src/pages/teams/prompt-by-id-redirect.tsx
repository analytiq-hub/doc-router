'use client';

import { useEffect, useState } from 'react';
import { useRouteParams } from '@/utils/useRouteParams';
import { useRouter } from '@/utils/appRouter';
import { DocRouterTeamApi } from '@/utils/api';
import { useMemo } from 'react';

interface PageProps {
  params: Promise<{ teamId: string; promptId: string }>;
}

export default function PromptByIdRedirectPage(props: PageProps) {
  const { teamId, promptId } = useRouteParams(props);
  const router = useRouter();
  const docRouterTeamApi = useMemo(() => new DocRouterTeamApi(teamId), [teamId]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const redirect = async () => {
      try {
        const response = await docRouterTeamApi.listPromptVersions({ promptId });
        const sorted = response.prompts.sort((a, b) => b.prompt_version - a.prompt_version);
        const latest = sorted[0];
        if (latest?.prompt_revid) {
          router.replace(`/teams/${teamId}/prompts/${latest.prompt_revid}`);
        } else {
          setError('Prompt not found');
        }
      } catch (err) {
        console.error('Failed to resolve prompt by ID:', err);
        setError('Failed to load prompt');
      }
    };

    if (promptId) {
      redirect();
    }
  }, [teamId, promptId, docRouterTeamApi, router]);

  if (error) {
    return (
      <div className="p-4 text-red-600">
        {error}
        <br />
        <button
          type="button"
          onClick={() => router.push(`/teams/${teamId}/prompts`)}
          className="mt-2 text-primary-600 underline"
        >
          Back to Prompts
        </button>
      </div>
    );
  }

  return (
    <div className="p-4 flex items-center gap-2">
      <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-primary-600" />
      Redirecting to prompt…
    </div>
  );
}
