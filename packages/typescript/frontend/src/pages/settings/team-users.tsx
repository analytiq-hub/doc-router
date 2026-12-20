'use client';

import React from 'react';
import { useRouteParams } from '@/utils/useRouteParams';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import TeamEdit from '@/components/TeamEdit';

interface Props {
  params: Promise<{ teamId: string }>;
}

export default function TeamUsersSettingsPage(props: Props) {
  const { teamId } = useRouteParams(props);
  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <SettingsPageHeader title="Users" subtitle="Who is in the team and what each may do." />
      <TeamEdit teamId={teamId} section="users" />
    </div>
  );
}