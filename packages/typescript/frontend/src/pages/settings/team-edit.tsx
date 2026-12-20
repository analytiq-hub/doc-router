'use client';

import React from 'react';
import { useRouteParams } from '@/utils/useRouteParams';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import TeamEdit from '@/components/TeamEdit';

interface TeamEditPageProps {
  params: Promise<{
    teamId: string;
  }>;
}

const TeamEditPage: React.FC<TeamEditPageProps> = (props) => {
  const { teamId } = useRouteParams(props);
  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <SettingsPageHeader title="General" subtitle="The team's name, type, and feature flags." />
      <TeamEdit teamId={teamId} section="general" />
    </div>
  );
};

export default TeamEditPage;