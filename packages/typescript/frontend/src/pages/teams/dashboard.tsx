'use client'

import Dashboard from '@/components/Dashboard';
import { TeamPageContainer } from '@/components/TeamPageContainer';
import { useRouteParams } from '@/utils/useRouteParams';

const DashboardPage: React.FC<{ params: Promise<{ teamId: string }> }> = (props) => {
  const { teamId } = useRouteParams(props);
  return (
    <TeamPageContainer>
      <Dashboard teamId={teamId} />
    </TeamPageContainer>
  );
};

export default DashboardPage;
