'use client';

import { useEffect, useState } from 'react';
import { useRouteParams } from '@/utils/useRouteParams';
import { useRouter } from '@/utils/appRouter';
import { DocRouterTeamApi } from '@/utils/api';
import { useMemo } from 'react';

interface PageProps {
  params: Promise<{ teamId: string; schemaId: string }>;
}

export default function SchemaByIdRedirectPage(props: PageProps) {
  const { teamId, schemaId } = useRouteParams(props);
  const router = useRouter();
  const docRouterTeamApi = useMemo(() => new DocRouterTeamApi(teamId), [teamId]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const redirect = async () => {
      try {
        const response = await docRouterTeamApi.listSchemaVersions({ schemaId });
        const sorted = response.schemas.sort((a, b) => b.schema_version - a.schema_version);
        const latest = sorted[0];
        if (latest?.schema_revid) {
          router.replace(`/teams/${teamId}/schemas/${latest.schema_revid}`);
        } else {
          setError('Schema not found');
        }
      } catch (err) {
        console.error('Failed to resolve schema by ID:', err);
        setError('Failed to load schema');
      }
    };

    if (schemaId) {
      redirect();
    }
  }, [teamId, schemaId, docRouterTeamApi, router]);

  if (error) {
    return (
      <div className="p-4 text-red-600">
        {error}
        <br />
        <button
          type="button"
          onClick={() => router.push(`/teams/${teamId}/schemas`)}
          className="mt-2 text-primary-600 underline"
        >
          Back to Schemas
        </button>
      </div>
    );
  }

  return (
    <div className="p-4 flex items-center gap-2">
      <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-primary-600" />
      Redirecting to schema…
    </div>
  );
}
