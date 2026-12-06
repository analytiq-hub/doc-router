import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { Alert, AlertDescription } from '@/components/ui/alert';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { useAppSession } from '@/contexts/AppSessionContext';
import { DocRouterAccountApi, getApiErrorMsg } from '@/utils/api';

/** Opened from the confirmation email: applies a pending email change (Phase 1a). */
export function ConfirmEmailChangePage() {
  const [searchParams] = useSearchParams();
  const token = searchParams.get('token') ?? '';
  const { session, refreshSession } = useAppSession();
  const api = useMemo(() => new DocRouterAccountApi(), []);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return; // confirm once (tokens are single-use; StrictMode runs effects twice)
    started.current = true;
    if (!token) {
      setResult({ ok: false, message: 'This confirmation link is missing its token.' });
      return;
    }
    api
      .confirmEmailChange(token)
      .then(async (res) => {
        setResult({ ok: true, message: `Your email address is now ${res.email}. Sign in with it from now on.` });
        await refreshSession();
      })
      .catch((e) => setResult({ ok: false, message: getApiErrorMsg(e) }));
  }, [api, token, refreshSession]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-background p-6">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>Confirm email change</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {result === null ? (
            <p className="text-sm text-muted-foreground">Confirming…</p>
          ) : (
            <Alert variant={result.ok ? 'success' : 'destructive'}>
              <AlertDescription>{result.message}</AlertDescription>
            </Alert>
          )}
          {result ? (
            <Link className="text-sm underline" to={session ? '/settings/user/profile' : '/auth/signin'}>
              {session ? 'Back to your profile' : 'Sign in'}
            </Link>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
