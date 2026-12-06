import { apiClient, fastApiBrowserBase, getApiErrorMsg } from '@/utils/api';

const FASTAPI_BASE = fastApiBrowserBase();
const FASTAPI_SESSION_PREFIX = fastApiBrowserBase();

/** The session token is set as an httpOnly cookie by the login response; it is never in the body. */
export type LoginResponse = {
  user: {
    id: string;
    email: string;
    name?: string | null;
    is_sysadmin: boolean;
  };
};

export type RegisterResponse = {
  success: boolean;
  message: string;
};

export async function registerWithPassword(
  email: string,
  password: string,
  name: string,
): Promise<RegisterResponse> {
  try {
    const response = await apiClient.post<RegisterResponse>('/v0/account/auth/register', {
      email,
      password,
      name,
    });
    return response.data;
  } catch (error) {
    throw new Error(getApiErrorMsg(error));
  }
}

export async function loginWithPassword(email: string, password: string): Promise<LoginResponse> {
  try {
    const response = await apiClient.post<LoginResponse>('/v0/account/auth/login', { email, password });
    return response.data;
  } catch (error) {
    throw new Error(getApiErrorMsg(error));
  }
}

export function oauthStartUrl(provider: 'google' | 'github', returnTo = '/dashboard'): string {
  const params = new URLSearchParams({ return_to: returnTo });
  if (typeof window !== 'undefined') {
    params.set('app_origin', window.location.origin);
  }
  return `${FASTAPI_BASE}/v0/account/auth/${provider}/start?${params.toString()}`;
}

export async function signOutClient(): Promise<void> {
  await fetch(`${FASTAPI_SESSION_PREFIX}/v0/account/auth/session`, {
    method: 'DELETE',
    headers: { 'X-Requested-With': 'XMLHttpRequest' },
    credentials: 'include',
  });
}
