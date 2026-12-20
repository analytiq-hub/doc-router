'use client';

import { useEffect, useState } from 'react';
import { useRouteParams } from '@/utils/useRouteParams';
import { useRouter } from '@/utils/appRouter';
import { DocRouterTeamApi } from '@/utils/api';
import { useMemo } from 'react';

interface PageProps {
  params: Promise<{ teamId: string; formId: string }>;
}

export default function FormByIdRedirectPage(props: PageProps) {
  const { teamId, formId } = useRouteParams(props);
  const router = useRouter();
  const docRouterTeamApi = useMemo(() => new DocRouterTeamApi(teamId), [teamId]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const redirect = async () => {
      try {
        const response = await docRouterTeamApi.listFormVersions({ formId });
        const sorted = response.forms.sort((a, b) => b.form_version - a.form_version);
        const latest = sorted[0];
        if (latest?.form_revid) {
          router.replace(`/teams/${teamId}/forms/${latest.form_revid}`);
        } else {
          setError('Form not found');
        }
      } catch (err) {
        console.error('Failed to resolve form by ID:', err);
        setError('Failed to load form');
      }
    };

    if (formId) {
      redirect();
    }
  }, [teamId, formId, docRouterTeamApi, router]);

  if (error) {
    return (
      <div className="p-4 text-red-600">
        {error}
        <br />
        <button
          type="button"
          onClick={() => router.push(`/teams/${teamId}/forms`)}
          className="mt-2 text-primary-600 underline"
        >
          Back to Forms
        </button>
      </div>
    );
  }

  return (
    <div className="p-4 flex items-center gap-2">
      <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-primary-600" />
      Redirecting to form…
    </div>
  );
}
