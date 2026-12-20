import { useParams } from 'react-router-dom';

import DocumentsPageClient from '@/pages/teams/documents-client';

export function TeamDocuments() {
  const { teamId } = useParams();
  if (!teamId) return null;
  return <DocumentsPageClient teamId={teamId} />;
}
