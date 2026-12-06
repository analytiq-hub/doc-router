'use client';

import { useEffect, useState } from 'react';
import { useRouter, useSearchParams } from '@/utils/appRouter';
import { useAppSession } from '@/contexts/AppSessionContext';

export default function AuthCompletePage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { refreshSession } = useAppSession();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const returnTo = searchParams.get('return_to') || '/dashboard';
    const dest = returnTo.startsWith('/') ? returnTo : '/dashboard';

    let cancelled = false;

    (async () => {
      try {
        // OAuth: FastAPI has already set the httpOnly session cookie. A ?token= is ignored:
        // accepting one would let a crafted link sign the visitor into someone else's account.
        await refreshSession();
        if (!cancelled) {
          router.replace(dest);
        }
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : 'Sign-in failed');
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [searchParams, router, refreshSession]);

  if (error) {
    return (
      <div className="flex flex-col items-center mt-8 px-4 text-red-600">
        {error}
      </div>
    );
  }

  return (
    <div className="flex flex-col items-center mt-8 px-4 text-gray-600">
      Completing sign-in…
    </div>
  );
}
