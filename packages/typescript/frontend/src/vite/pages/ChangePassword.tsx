import React, { useMemo, useState } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';

import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { appName } from '@/config/branding';
import { useAppSession } from '@/contexts/AppSessionContext';
import { DocRouterAccountApi, getApiErrorMsg } from '@/utils/api';
import { signOutClient } from '@/utils/backendAuth';

const MIN_PASSWORD_LENGTH = 8;

function safeReturnPath(from: string | null): string {
  if (!from || !from.startsWith('/') || from.startsWith('//') || from.startsWith('/auth/')) {
    return '/dashboard';
  }
  return from;
}

/**
 * First sign-in with a bootstrap password (Phase 1b): the account must set a new password before
 * using the app. `RequireAuth` sends every app route here while the session reports
 * `passwordChangeRequired`; there is no way to skip it other than signing out.
 */
export function ChangePasswordPage() {
  const { session, status, refreshSession } = useAppSession();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const returnTo = safeReturnPath(searchParams.get('from'));
  const api = useMemo(() => new DocRouterAccountApi(), []);

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (status === 'loading') {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-primary-600 border-t-transparent" />
      </div>
    );
  }
  if (!session) {
    return <Navigate to={`/auth/signin?from=${encodeURIComponent('/auth/change-password')}`} replace />;
  }
  if (!session.user.passwordChangeRequired) {
    return <Navigate to={returnTo} replace />;
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (newPassword.length < MIN_PASSWORD_LENGTH) {
      setError(`The new password must be at least ${MIN_PASSWORD_LENGTH} characters long.`);
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("The new passwords don't match.");
      return;
    }
    if (newPassword === currentPassword) {
      setError('Choose a password different from the initial one.');
      return;
    }
    setBusy(true);
    try {
      await api.updateUser(session.user.id, { password: newPassword, current_password: currentPassword });
      await refreshSession(); // the response set a fresh session cookie; reload the session flags
      navigate(returnTo, { replace: true });
    } catch (err) {
      setError(getApiErrorMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const handleSignOut = async () => {
    await signOutClient();
    await refreshSession();
    navigate('/auth/signin', { replace: true });
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-background p-6">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>Set a new password</CardTitle>
          <CardDescription>
            Your {appName} account ({session.user.email}) still uses its initial password. Set a new
            password to continue.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {error ? (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}
          <form onSubmit={handleSubmit} noValidate>
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="current-password">Initial password</FieldLabel>
                <Input
                  id="current-password"
                  type="password"
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  autoFocus
                  required
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="new-password">New password</FieldLabel>
                <Input
                  id="new-password"
                  type="password"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  required
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="confirm-password">Confirm new password</FieldLabel>
                <Input
                  id="confirm-password"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                />
              </Field>
              <Button
                type="submit"
                className="w-full"
                disabled={busy || !currentPassword || !newPassword || !confirmPassword}
              >
                {busy ? 'Saving…' : 'Set password and continue'}
              </Button>
              <Button type="button" variant="ghost" className="w-full" onClick={() => void handleSignOut()}>
                Sign out
              </Button>
            </FieldGroup>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
