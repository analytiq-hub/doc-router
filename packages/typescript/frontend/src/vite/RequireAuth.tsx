import { Navigate, Outlet, useLocation } from 'react-router-dom';

import { useAppSession } from '@/contexts/AppSessionContext';

function AuthSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center">
      <div className="h-8 w-8 animate-spin rounded-full border-2 border-primary-600 border-t-transparent" />
    </div>
  );
}

/** Signed-in users only; otherwise send to sign-in with return URL. An account still on its
 * bootstrap password is sent to set a new one first (Phase 1b). */
export function RequireAuth() {
  const { session, status } = useAppSession();
  const location = useLocation();

  if (status === 'loading') return <AuthSpinner />;
  const from = location.pathname + location.search;
  if (status === 'unauthenticated') {
    return <Navigate to={`/auth/signin?from=${encodeURIComponent(from)}`} replace />;
  }
  if (session?.user?.passwordChangeRequired) {
    return <Navigate to={`/auth/change-password?from=${encodeURIComponent(from)}`} replace />;
  }
  return <Outlet />;
}
