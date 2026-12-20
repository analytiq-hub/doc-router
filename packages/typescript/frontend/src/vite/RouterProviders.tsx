import { Outlet } from 'react-router-dom';

import { TeamProvider } from '@/contexts/TeamContext';

/** Session-level providers; Formio mounts under `TeamLayout` only. */
export function RouterProviders() {
  return (
    <TeamProvider>
      <Outlet />
    </TeamProvider>
  );
}
