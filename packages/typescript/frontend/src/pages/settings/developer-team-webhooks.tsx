'use client';

import React from 'react';
import TeamWebhooks from '@/components/TeamWebhooks';
import { useTeam } from '@/contexts/TeamContext';

const TeamWebhooksDeveloperPage: React.FC = () => {
  const { currentTeam, isLoading } = useTeam();

  return (
      <div>
        {isLoading ? (
          <div className="text-sm text-gray-600">Loading teams…</div>
        ) : !currentTeam?.id ? (
          <div className="text-sm text-gray-600">
            Select a team from the top-right team dropdown to configure webhooks.
          </div>
        ) : (
          <TeamWebhooks teamId={currentTeam.id} />
        )}
      </div>
  );
};

export default TeamWebhooksDeveloperPage;

