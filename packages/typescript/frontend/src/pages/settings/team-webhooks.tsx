'use client';

import { useEffect } from 'react';
import { useRouter } from '@/utils/appRouter';

/**
 * Webhooks are now managed from Settings -> User -> Developer -> Team Webhooks.
 * Keep this route as a backward-compatible entry point.
 */
const TeamWebhooksPage = () => {
  const router = useRouter();

  useEffect(() => {
    router.replace('/settings/user/developer/team-webhooks');
  }, [router]);

  return null;
};

export default TeamWebhooksPage;

