'use client'

import React from 'react';
import { useParams } from '@/utils/appRouter';
import SubscriptionManager from '@/components/SubscriptionManager';
import { useAppSession } from '@/utils/useAppSession';

export default function TeamSubscriptionPage() {
  const params = useParams();
  const teamId = params.teamId as string;
  const { session } = useAppSession();

  if (!session?.user) {
    return <div>Loading...</div>;
  }

  return (
    <div className="space-y-6">
      <SubscriptionManager teamId={teamId} />
    </div>
  );
} 