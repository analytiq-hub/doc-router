'use client';

import FlowDetailPageClient from '@/pages/teams/flow-detail-client';
import { useRouteParams } from '@/utils/useRouteParams';

export default function TeamFlowDetailPage(props: {
  params: Promise<{ teamId: string; flowId: string }>;
}) {
  const { teamId, flowId } = useRouteParams(props);
  return (
    <FlowDetailPageClient
      key={`${teamId}:${flowId}`}
      teamId={teamId}
      flowId={flowId}
    />
  );
}
