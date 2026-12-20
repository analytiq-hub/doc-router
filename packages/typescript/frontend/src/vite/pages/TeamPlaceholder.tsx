import { Link, useLocation, useParams } from 'react-router-dom';

/** Fallback when no team child route matches (should be rare). */
export function TeamPlaceholderPage() {
  const { teamId, '*': splat } = useParams();
  const location = useLocation();
  const subpath =
    typeof splat === 'string' && splat.length > 0
      ? `/${splat}`
      : location.pathname.replace(/^\/teams\/[^/]+/, '') || '';

  return (
    <main className="mx-auto mt-16 max-w-lg space-y-4 p-6">
      <h1 className="text-xl font-semibold text-gray-900">Unknown team route</h1>
      <p className="text-sm text-gray-600">
        Team <code className="rounded bg-gray-100 px-1 text-xs">{teamId}</code>
        {subpath && (
          <>
            {' '}
            path <code className="rounded bg-gray-100 px-1 text-xs">{subpath}</code>
          </>
        )}
      </p>
      <p className="text-sm text-gray-600">
        This path is not registered in the Vite router. Check{' '}
        <code className="text-xs">src/router.tsx</code> or file a bug if a screen is missing.
      </p>
      <Link className="text-sm text-primary-600 hover:underline" to={`/teams/${teamId}/dashboard`}>
        Go to team dashboard
      </Link>
    </main>
  );
}
