"use client";

import React, { useEffect, useMemo, useState } from 'react';
import type { AuthCapabilities } from '@docrouter/sdk';
import { useRouter, useSearchParams } from '@/utils/appRouter';
import { loginWithPassword, oauthStartUrl, registerWithPassword } from '@/utils/backendAuth';
import { useAppSession } from '@/contexts/AppSessionContext';
import { DocRouterAccountApi } from '@/utils/api';
import { appName } from '@/config/branding';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { Button, buttonVariants } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, FieldGroup, FieldLabel, FieldSeparator } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';

// Shown when the capabilities request fails: the sign-in page as it was before.
const ALL_CAPABILITIES: AuthCapabilities = { email_enabled: true, registration_enabled: true, google: true, github: true };

export default function SigninPage() {
  const [error, setError] = useState<string | null>(null);
  const [isLoginMode, setIsLoginMode] = useState(true);
  // Register needs email (verification); OAuth buttons need their provider configured.
  const [capabilities, setCapabilities] = useState<AuthCapabilities | null>(null);
  const accountApi = useMemo(() => new DocRouterAccountApi(), []);

  useEffect(() => {
    let cancelled = false;
    accountApi
      .getAuthCapabilities()
      .then((caps) => !cancelled && setCapabilities(caps))
      .catch(() => !cancelled && setCapabilities(ALL_CAPABILITIES));
    return () => {
      cancelled = true;
    };
  }, [accountApi]);

  const registrationEnabled = Boolean(capabilities?.registration_enabled);
  const showGoogle = Boolean(capabilities?.google);
  const showGithub = Boolean(capabilities?.github);
  const [formData, setFormData] = useState({
    email: '',
    password: '',
    name: '',
  });
  const router = useRouter();
  const searchParams = useSearchParams();
  const returnTo = (() => {
    const from = searchParams.get('from') || searchParams.get('callbackUrl');
    return from && from.startsWith('/') && !from.startsWith('//') ? from : '/dashboard';
  })();
  const { refreshSession } = useAppSession();
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // AWS Marketplace AMI, before the admin's first password change: explain how to sign in.
  const initialAdminSignIn = isLoginMode && Boolean(capabilities?.initial_admin_sign_in);
  useEffect(() => {
    if (capabilities?.initial_admin_sign_in) {
      setFormData((prev) => (prev.email ? prev : { ...prev, email: 'admin' }));
    }
  }, [capabilities?.initial_admin_sign_in]);

  const handleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setFormData({
      ...formData,
      [e.target.name]: e.target.value,
    });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isLoginMode) {
      await handleLogin(formData.email, formData.password);
    } else {
      await handleRegister(formData.email, formData.password, formData.name);
    }
  };

  const handleLogin = async (email: string, password: string) => {
    try {
      setError(null);
      await loginWithPassword(email, password); // sets the httpOnly session cookie
      await refreshSession();
      router.replace(returnTo);
    } catch (loginError) {
      console.error('Login error:', loginError);
      setError(loginError instanceof Error ? loginError.message : 'Login failed. Please try again.');
    }
  };

  const handleRegister = async (email: string, password: string, name: string) => {
    try {
      setError(null);
      const data = await registerWithPassword(email, password, name);
      setSuccessMessage(
        data.message || 'Registration successful. Please check your email to verify your account.',
      );
      setIsLoginMode(true);
    } catch (registerError) {
      console.error('Registration error:', registerError);
      setError(registerError instanceof Error ? registerError.message : 'Registration failed');
    }
  };

  const handleSocialLogin = (provider: 'google' | 'github') => {
    window.location.href = oauthStartUrl(provider, returnTo);
  };

  return (
    <div className="flex min-h-full flex-col md:flex-row">
      <aside className="flex flex-col justify-between gap-8 bg-brand p-8 text-brand-foreground md:w-5/12 md:p-12">
        <div />
        <div className="flex flex-col gap-2">
          <h1 className="text-3xl font-semibold md:text-4xl">{appName}</h1>
          <p className="text-brand-foreground/90">AI-powered document processing for your ERP.</p>
        </div>
        <p className="hidden text-sm text-brand-foreground/80 md:block">
          &copy; {new Date().getFullYear()} {appName}
        </p>
      </aside>

      <main className="flex flex-1 items-center justify-center p-6">
        <Card className="w-full max-w-sm">
          <CardHeader>
            <CardTitle>{isLoginMode ? 'Sign in' : 'Register'}</CardTitle>
            <CardDescription>
              {isLoginMode
                ? showGoogle || showGithub
                  ? 'Use your email and password, or a connected account.'
                  : 'Use your email or username and password.'
                : 'Create an account to get started.'}
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            {initialAdminSignIn ? (
              <Alert data-testid="initial-admin-sign-in">
                <AlertDescription>
                  <span className="font-medium text-foreground">First sign-in:</span> username{' '}
                  <code className="font-mono">admin</code>, password: this server&apos;s{' '}
                  <b>EC2 instance ID</b> (EC2 console → Instances, for example{' '}
                  <code className="font-mono">i-0123456789abcdef0</code>). You&apos;ll set a new password next.
                </AlertDescription>
              </Alert>
            ) : null}
            {error ? (
              <Alert variant="destructive">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            ) : null}
            {successMessage ? (
              <Alert variant="success">
                <AlertDescription>{successMessage}</AlertDescription>
              </Alert>
            ) : null}

            <form onSubmit={handleSubmit} noValidate>
              <FieldGroup>
                {!isLoginMode ? (
                  <Field>
                    <FieldLabel htmlFor="name">Name</FieldLabel>
                    <Input
                      id="name"
                      name="name"
                      value={formData.name}
                      onChange={handleInputChange}
                      autoComplete="name"
                      required
                    />
                  </Field>
                ) : null}
                <Field>
                  {/* Sign-in accepts any account name, not only emails (e.g. the AMI's bootstrap `admin`). */}
                  <FieldLabel htmlFor="email">{isLoginMode ? 'Email or username' : 'Email'}</FieldLabel>
                  <Input
                    id="email"
                    name="email"
                    type={isLoginMode ? 'text' : 'email'}
                    autoComplete={isLoginMode ? 'username' : 'email'}
                    value={formData.email}
                    onChange={handleInputChange}
                    required
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="password">Password</FieldLabel>
                  <Input
                    id="password"
                    name="password"
                    type="password"
                    autoComplete={isLoginMode ? 'current-password' : 'new-password'}
                    value={formData.password}
                    onChange={handleInputChange}
                    required
                  />
                </Field>
                <Button type="submit" className="w-full">
                  {isLoginMode ? 'Sign in' : 'Register'}
                </Button>
                {registrationEnabled || !isLoginMode ? (
                  <Button
                    type="button"
                    variant="link"
                    className="w-full"
                    onClick={() => {
                      setIsLoginMode(!isLoginMode);
                      setError(null);
                      setSuccessMessage(null);
                    }}
                  >
                    {isLoginMode ? "Don't have an account? Register" : 'Already have an account? Sign in'}
                  </Button>
                ) : null}
              </FieldGroup>
            </form>

            {showGoogle || showGithub ? (
              <>
                <FieldSeparator>Or</FieldSeparator>

                <div className="flex flex-col gap-2">
                  {showGoogle ? (
                    <Button type="button" onClick={() => handleSocialLogin('google')}>
                      Sign in with Google
                    </Button>
                  ) : null}
                  {showGithub ? (
                    <button
                      type="button"
                      onClick={() => handleSocialLogin('github')}
                      className={cn(buttonVariants({ variant: 'outline' }), 'w-full')}
                    >
                      Sign in with GitHub
                    </button>
                  ) : null}
                </div>
              </>
            ) : null}
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
