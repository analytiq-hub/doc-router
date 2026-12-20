import { useEffect, useMemo } from 'react';
import { useAppSession } from '@/contexts/AppSessionContext';
import { DocRouterAccountApi } from '@/utils/api';
import type { AppSession } from '@/types/AppSession';
import { toast } from 'sonner';
import { toastActionError } from '@/utils/toastActionError';

/**
 * After auth, send the user to their first team dashboard or team settings.
 * `navigate` accepts SPA router paths (Next or React Router).
 */
export function useDashboardRedirect(navigate: (path: string) => void) {
  const { session, status } = useAppSession();
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), []);

  useEffect(() => {
    const redirectToDashboard = async () => {
      if (status === 'authenticated') {
        try {
          const appSession = session as AppSession | null;
          if (!appSession?.user?.id) {
            console.warn('No user ID found in session');
            return;
          }

          const response = await docRouterAccountApi.listTeams({ userId: appSession.user.id });
          const { teams } = response;

          if (teams && teams.length > 0) {
            navigate(`/teams/${teams[0].id}/dashboard`);
          } else {
            toast.error('No teams found');
            navigate('/settings/teams');
          }
        } catch (error) {
          console.error('Error fetching teams:', error);
          toastActionError('Failed to fetch teams', error);
          navigate('/settings/teams');
        }
      } else if (status === 'unauthenticated') {
        navigate('/auth/signin');
      }
    };

    void redirectToDashboard();
  }, [navigate, status, session, docRouterAccountApi]);
}
