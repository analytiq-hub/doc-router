'use client'

import React from 'react';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import TeamTokenManager from '@/components/TeamTokenManager';

const TeamTokensPage: React.FC = () => {
  return (
    <div className="flex flex-col gap-4">
      <SettingsPageHeader
        title="Team tokens"
        subtitle="API tokens scoped to the team selected in the header."
      />
      <TeamTokenManager />
    </div>
  );
};

export default TeamTokensPage;