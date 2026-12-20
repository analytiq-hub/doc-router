'use client';

import DocumentViewerPage from '@/components/doc/DocumentViewerPage';
import { useRouteParams } from '@/utils/useRouteParams';

export default function TeamDocumentPage(props: {
  params: Promise<{ teamId: string; id: string }>;
}) {
  const { teamId, id } = useRouteParams(props);
  return <DocumentViewerPage teamId={teamId} id={id} />;
}
