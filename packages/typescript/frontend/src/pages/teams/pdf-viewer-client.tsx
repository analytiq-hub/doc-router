"use client"

import DocumentViewerPage from '@/components/doc/DocumentViewerPage';

interface PDFViewerClientProps {
  teamId: string;
  id: string;
}

/** Legacy wrapper; routes use DocumentViewerPage directly. */
export default function PDFViewerClient({ teamId, id }: PDFViewerClientProps) {
  return <DocumentViewerPage teamId={teamId} id={id} />;
}
