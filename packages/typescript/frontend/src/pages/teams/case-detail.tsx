'use client';

import CaseDetailView from '@/components/CaseDetailView';
import { useRouteParams } from '@/utils/useRouteParams';

export default function CaseDetailPage(props: {
  params: Promise<{ teamId: string; caseId: string }>;
}) {
  const { teamId, caseId } = useRouteParams(props);
  return (
    <div className="p-4 max-w-6xl mx-auto">
      <CaseDetailView teamId={teamId} caseId={caseId} />
    </div>
  );
}
