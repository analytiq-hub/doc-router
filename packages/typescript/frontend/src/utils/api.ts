import axios, { isAxiosError } from 'axios';
import { AppSession } from '@/types/AppSession';
import { DocRouterTeam, DocRouterAccount } from '@docrouter/sdk';
import type { ListTeamsResponse } from '@docrouter/sdk';

// Session cache to avoid repeated calls
let sessionCache: { session: AppSession | null; timestamp: number } | null = null;
const SESSION_CACHE_DURATION = 30000; // 30 seconds

// Global session reference for context-based access
let globalSession: AppSession | null = null;

export function setGlobalSession(session: AppSession | null): void {
  globalSession = session;
}

export function getGlobalSession(): AppSession | null {
  return globalSession;
}

export async function getCachedSession(): Promise<AppSession | null> {
  // First try to use global session from context
  if (globalSession) {
    return globalSession;
  }
  
  const now = Date.now();
  
  if (sessionCache && (now - sessionCache.timestamp) < SESSION_CACHE_DURATION) {
    return sessionCache.session;
  }
  
  try {
    const response = await fetch(`${FASTAPI_SESSION_FETCH_PREFIX}/v0/account/auth/session`, {
      credentials: 'include',
    });
    if (!response.ok) {
      sessionCache = { session: null, timestamp: now };
      return null;
    }
    const data = await response.json();
    const session = (data.session as AppSession | null) ?? null;
    sessionCache = { session, timestamp: now };
    return session;
  } catch {
    sessionCache = { session: null, timestamp: now };
    return null;
  }
}

// Function to invalidate session cache
export function invalidateSessionCache(): void {
  sessionCache = null;
  globalSession = null;
}

import { publicFastApiFrontendUrl } from '@/config/publicEnv';
import { toast } from 'sonner';

/** Same-origin API prefix for browser calls (compose/nginx proxy at `/fastapi`). */
export function fastApiBrowserBase(): string {
  const raw = publicFastApiFrontendUrl();
  if (raw.startsWith('http://') || raw.startsWith('https://')) {
    return '/fastapi';
  }
  return raw.replace(/\/$/, '') || '/fastapi';
}

/** A page the backend serves itself, such as `docs` (same origin in dev, compose, and kind). */
export function fastApiHref(path: string): string {
  const base = fastApiBrowserBase().replace(/\/$/, '') || '/fastapi';
  return `${base}/${path.replace(/^\//, '')}`;
}

/** OpenAPI / Swagger UI. */
export function fastApiDocsHref(): string {
  return fastApiHref('docs');
}

const fastApiBrowserBaseUrl = fastApiBrowserBase();
const FASTAPI_SESSION_FETCH_PREFIX = fastApiBrowserBase();

const api = axios.create({
  baseURL: fastApiBrowserBaseUrl, 
  headers: {
    'Content-Type': 'application/json',
    // Required by the server for cookie-authenticated changes (CSRF protection).
    'X-Requested-With': 'XMLHttpRequest',
  },
  withCredentials: true,
});

// Export for custom (non-SDK) backend endpoints.
export const apiClient = api;

function isPublicAccountAuthRequest(url: string | undefined): boolean {
  if (!url) {
    return false;
  }
  return (
    url.includes('/v0/account/auth/login')
    || url.includes('/v0/account/auth/register')
  );
}

// The httpOnly session cookie (withCredentials) authenticates every browser call; no Bearer token.
api.interceptors.request.use(async (config) => {
  if (isPublicAccountAuthRequest(config.url)) {
    delete config.headers.Authorization;
  }
  return config;
}, (error) => {
  return Promise.reject(error);
});

// Add a request queue to handle concurrent requests during token refresh
let isRefreshing = false;
let failedQueue: Array<{
  resolve: (value?: unknown) => void;
  reject: (error: Error) => void;
}> = [];

const processQueue = (error: Error | null = null) => {
  failedQueue.forEach(prom => {
    if (error) {
      prom.reject(error);
    } else {
      prom.resolve();
    }
  });
  failedQueue = [];
};

const SESSION_EXPIRED_TOAST_ID = 'session-expired';

// Add a response interceptor that handles all errors
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    // Handle 402 errors (payment required)
    if (error.response?.status === 402) {
      toast.error('Insufficient credits. Please upgrade your plan to continue using AI features.', {
        id: 'payment-required',
        duration: 8000,
      });
      return Promise.reject(error);
    }

    // Handle 401 errors (unauthorized)
    if (error.response?.status === 401 && !originalRequest._retry) {
      if (isRefreshing) {
        return new Promise((resolve, reject) => {
          failedQueue.push({ resolve, reject });
        })
          .then(() => api(originalRequest))
          .catch(() => {
            toast.error('Your session has expired. Please login again.', { id: SESSION_EXPIRED_TOAST_ID });
            return Promise.reject(new Error('Session expired'));
          });
      }

      originalRequest._retry = true;
      isRefreshing = true;

      try {
        // Invalidate cache and get fresh session on 401
        invalidateSessionCache();
        const session = await getCachedSession();
        if (!session) {
          throw new Error('Session expired');
        }
        processQueue();
        return api(originalRequest);
      } catch (refreshError) {
        processQueue(refreshError instanceof Error ? refreshError : new Error('Token refresh failed'));
        toast.error('Your session has expired. Please login again.', { id: SESSION_EXPIRED_TOAST_ID });
        return Promise.reject(refreshError);
      } finally {
        isRefreshing = false;
      }
    }

    // For all other errors, just pass through the error without showing toast
    if (isAxiosError(error)) {
      const responseData = error.response?.data as { detail?: string };
      if (responseData?.detail) {
        return Promise.reject(new Error(responseData.detail));
      }
    }

    return Promise.reject(error);
  }
);

export class DocRouterTeamApi extends DocRouterTeam {
 constructor(teamId: string) {
    super({
      baseURL: fastApiBrowserBaseUrl,
      teamToken: '', // Empty token so tokenProvider will be used
      teamId: teamId,
    });

    // Cookie auth: an empty token means no Authorization header; the session cookie is sent.
    this.getHttpClient().updateTokenProvider(async () => '');
  }

  /** DELETE case — returns HTTP status (200 sync unassign, 202 cascade started). */
  async deleteCaseWithStatus(params: {
    caseId: string;
    cascade?: boolean;
  }): Promise<{ message: string; status: number }> {
    const { caseId, cascade = false } = params;
    const response = await apiClient.delete<{ message: string }>(
      `/v0/teams/${this.teamId}/cases/${encodeURIComponent(caseId)}`,
      { params: { cascade } },
    );
    return { message: response.data?.message ?? '', status: response.status };
  }
}

// In-flight promise cache for listTeams to avoid duplicate concurrent requests
const listTeamsInFlight = new Map<string, Promise<ListTeamsResponse>>();
// Short-lived TTL cache so sequential calls (e.g. right after first resolves) reuse the response
const LIST_TEAMS_TTL_MS = 5000;
const listTeamsTtlCache = new Map<string, { response: ListTeamsResponse; ts: number }>();

function listTeamsCacheKey(params?: {
  userId?: string;
  teamId?: string;
  nameSearch?: string;
  memberSearch?: string;
  skip?: number;
  limit?: number;
}): string {
  if (!params) return 'default';
  const p = params;
  return [
    p.userId ?? '',
    p.teamId ?? '',
    p.nameSearch ?? '',
    p.memberSearch ?? '',
    p.skip ?? 0,
    p.limit ?? 10,
  ].join('|');
}

export class DocRouterAccountApi extends DocRouterAccount {
  constructor() {
    super({
      baseURL: fastApiBrowserBaseUrl,
      accountToken: '', // Empty token so tokenProvider will be used
    });

    this.getHttpClient().updateTokenProvider(async () => '');
  }

  /**
   * Override to deduplicate listTeams: in-flight requests share one promise,
   * and a short TTL cache avoids a second network call when a duplicate runs right after the first resolves.
   */
  override async listTeams(params?: Parameters<DocRouterAccount['listTeams']>[0]): Promise<ListTeamsResponse> {
    const key = listTeamsCacheKey(params);

    const now = Date.now();
    const ttlEntry = listTeamsTtlCache.get(key);
    if (ttlEntry && now - ttlEntry.ts < LIST_TEAMS_TTL_MS) return ttlEntry.response;

    const inFlight = listTeamsInFlight.get(key);
    if (inFlight) return inFlight;

    const promise = super.listTeams(params).then((response) => {
      listTeamsTtlCache.set(key, { response, ts: Date.now() });
      return response;
    }).finally(() => {
      listTeamsInFlight.delete(key);
    });
    listTeamsInFlight.set(key, promise);
    return promise;
  }
}

export function getApiErrorMsg(error: unknown): string {
  // Components often keep an already-formatted message as state (e.g. "The current password is
  // wrong") and hand it to <ErrorAlert>/<FormDialog error>: show it as is.
  if (typeof error === 'string' && error.trim()) {
    return error;
  }
  if (error instanceof Error) {
    return error.message;
  }
  
  if (isAxiosError(error)) {
    const responseData = error.response?.data as { detail?: string };
    if (responseData?.detail) {
      return responseData.detail;
    }
    if (error.message) {
      return error.message;
    }
  }

  // Fallback for unknown error types
  return 'An unexpected error occurred. Please try again.';
}

/** Plain-text combined message (e.g. inline labels). Prefer {@link toastActionError} for toasts. */
export function formatActionError(action: string, error: unknown): string {
  return `${action}: ${getApiErrorMsg(error)}`;
}

