'use client'

import DocumentsPageClient from '@/pages/teams/documents-client';
import { useRouteParams } from '@/utils/useRouteParams';

export default function DocumentsPage(props: {
  params: Promise<{ teamId: string }>;
}) {
  const { teamId } = useRouteParams(props);
  return <DocumentsPageClient teamId={teamId} />;
}
