import { useParams } from 'react-router-dom';

import DocumentViewerPage from '@/components/doc/DocumentViewerPage';

export function TeamDocumentViewer() {
  const { teamId, id } = useParams();
  if (!teamId || !id) return null;
  return <DocumentViewerPage teamId={teamId} id={id} />;
}
