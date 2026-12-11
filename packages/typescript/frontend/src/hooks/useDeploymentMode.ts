import { useEffect, useState } from 'react';
import { DocRouterAccountApi } from '@/utils/api';

export const AWS_MARKETPLACE = 'aws-marketplace';

// DEPLOYMENT_MODE does not change while the app runs: fetch it once per page load.
let cached: Promise<string> | null = null;

export function fetchDeploymentMode(): Promise<string> {
  if (!cached) {
    cached = new DocRouterAccountApi()
      .getAuthCapabilities()
      .then((caps) => caps.deployment_mode ?? 'default')
      .catch(() => {
        cached = null; // retry on the next call
        return 'default';
      });
  }
  return cached;
}

/** The server's DEPLOYMENT_MODE ("default" or "aws-marketplace"); null until known. */
export function useDeploymentMode(): { mode: string | null; isAwsMarketplace: boolean } {
  const [mode, setMode] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    void fetchDeploymentMode().then((m) => !cancelled && setMode(m));
    return () => {
      cancelled = true;
    };
  }, []);
  return { mode, isAwsMarketplace: mode === AWS_MARKETPLACE };
}

/** Test helper: forget the cached mode. */
export function resetDeploymentModeCache(): void {
  cached = null;
}
