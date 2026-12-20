import { useState, useEffect, useCallback, useMemo } from 'react';
import { Team } from '@docrouter/sdk';
import { DocRouterAccountApi } from '@/utils/api';
import { useTeam } from '@/contexts/TeamContext';

export const useTeamData = (teamId: string) => {
  const [team, setTeam] = useState<Team | null>(null);
  const [loading, setLoading] = useState(true);
  const { refreshTeams } = useTeam();
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), []);

  const fetchTeam = useCallback(async () => {
    try {
      setLoading(true);
      const fetched = await docRouterAccountApi.getTeam(teamId);
      setTeam(fetched);
    } catch (error) {
      console.error('Error fetching team:', error);
    } finally {
      setLoading(false);
    }
  }, [teamId, docRouterAccountApi]);

  const refreshData = async () => {
    await refreshTeams();
    await fetchTeam();
  };

  useEffect(() => {
    fetchTeam();
  }, [fetchTeam]);

  return {
    team,
    loading,
    refreshData,
    fetchTeam
  };
}; 