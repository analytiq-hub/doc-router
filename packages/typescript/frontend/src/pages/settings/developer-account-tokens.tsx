'use client'

import React from 'react';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import AccountTokenManager from '@/components/AccountTokenManager';
import { useAppSession } from '@/contexts/AppSessionContext';
import { isSysAdmin } from '@/utils/roles';

const AccountTokensPage: React.FC = () => {
  const { session } = useAppSession();
  return (
    <div className="flex flex-col gap-4">
      <SettingsPageHeader
        title="Account tokens"
        subtitle="Personal API tokens for scripts and integrations (not organization-scoped)."
      />
      {isSysAdmin(session) ? (
        <AccountTokenManager />
      ) : (
        <p className="text-sm text-muted-foreground">
          Account tokens are available to system administrators only. Use an organization API token
          (Organization settings → API tokens) for scripts and integrations.
        </p>
      )}
    </div>
  );
};

export default AccountTokensPage;