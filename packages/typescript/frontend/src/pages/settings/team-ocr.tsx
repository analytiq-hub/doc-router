'use client';

import React from 'react';
import { useRouteParams } from '@/utils/useRouteParams';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import TeamEdit from '@/components/TeamEdit';

interface Props {
  params: Promise<{ teamId: string }>;
}

export default function TeamOcrSettingsPage(props: Props) {
  const { teamId } = useRouteParams(props);
  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <SettingsPageHeader title="OCR" subtitle="How the text of this team's documents is extracted." />
      <TeamEdit teamId={teamId} section="ocr" />
    </div>
  );
}