import { useMemo } from 'react';
import { DocRouterTeamApi } from '@/utils/api';

export function useFlowApi(teamId: string): DocRouterTeamApi {
  return useMemo(() => new DocRouterTeamApi(teamId), [teamId]);
}

