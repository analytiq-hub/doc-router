/** @vitest-environment jsdom */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CAP_CONFIG_WRITE, CAP_DOCUMENTS_WRITE } from '@/utils/teamCapabilities';

const replaceMock = vi.fn();
const fetchTeamPermissionsMeMock = vi.fn();

vi.mock('@/utils/appRouter', () => ({
  useRouter: () => ({
    replace: replaceMock,
    push: vi.fn(),
  }),
}));

vi.mock('@/utils/teamPermissionsMe', () => ({
  fetchTeamPermissionsMe: (...args: unknown[]) => fetchTeamPermissionsMeMock(...args),
}));

const useAppSessionMock = vi.fn();
vi.mock('@/contexts/AppSessionContext', () => ({
  useAppSession: () => useAppSessionMock(),
}));

function sessionFixture() {
  return {
    session: { user: { id: 'user-1' } },
    status: 'authenticated' as const,
  };
}

describe('useTeamPermissions', () => {
  beforeEach(() => {
    replaceMock.mockReset();
    fetchTeamPermissionsMeMock.mockReset();
    useAppSessionMock.mockReturnValue(sessionFixture());
  });

  it('is not ready without teamId', async () => {
    const { useTeamPermissions } = await import('./useTeamPermissions');
    const { result } = renderHook(() => useTeamPermissions(undefined));
    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });
    expect(result.current.ready).toBe(false);
    expect(result.current.hasCapability(CAP_CONFIG_WRITE)).toBe(false);
    expect(fetchTeamPermissionsMeMock).not.toHaveBeenCalled();
  });

  it('loads capabilities and exposes hasCapability when ready', async () => {
    fetchTeamPermissionsMeMock.mockResolvedValue({
      capabilities: ['config.read', 'config.write'],
      permission_group_ids: ['builder'],
      persona: 'builder',
    });
    const { useTeamPermissions } = await import('./useTeamPermissions');
    const { result } = renderHook(() => useTeamPermissions('team-abc'));

    await waitFor(() => {
      expect(result.current.ready).toBe(true);
    });
    expect(result.current.hasCapability(CAP_CONFIG_WRITE)).toBe(true);
    expect(result.current.hasCapability(CAP_DOCUMENTS_WRITE)).toBe(false);
    expect(fetchTeamPermissionsMeMock).toHaveBeenCalledWith('team-abc', 'user-1');
  });

  it('hasCapability is false while loading', async () => {
    let resolveFetch: (value: unknown) => void = () => {};
    fetchTeamPermissionsMeMock.mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );
    const { useTeamPermissions } = await import('./useTeamPermissions');
    const { result } = renderHook(() => useTeamPermissions('team-abc'));

    expect(result.current.loading).toBe(true);
    expect(result.current.hasCapability(CAP_CONFIG_WRITE)).toBe(false);

    await act(async () => {
      resolveFetch({
        capabilities: ['config.write'],
        permission_group_ids: ['builder'],
        persona: 'builder',
      });
    });
    await waitFor(() => {
      expect(result.current.hasCapability(CAP_CONFIG_WRITE)).toBe(true);
    });
  });
});

describe('useTeamCapabilityRouteGuard', () => {
  beforeEach(() => {
    replaceMock.mockReset();
    fetchTeamPermissionsMeMock.mockReset();
    useAppSessionMock.mockReturnValue(sessionFixture());
  });

  it('redirects when the user lacks the capability', async () => {
    fetchTeamPermissionsMeMock.mockResolvedValue({
      capabilities: ['config.read'],
      permission_group_ids: ['viewer'],
      persona: 'viewer',
    });
    const { useTeamCapabilityRouteGuard } = await import('./useTeamPermissions');
    renderHook(() =>
      useTeamCapabilityRouteGuard('/teams/team-abc/schemas', 'team-abc', CAP_CONFIG_WRITE),
    );

    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith('/teams/team-abc/schemas');
    });
  });

  it('does not redirect when the user has the capability', async () => {
    fetchTeamPermissionsMeMock.mockResolvedValue({
      capabilities: ['config.read', 'config.write'],
      permission_group_ids: ['builder'],
      persona: 'builder',
    });
    const { useTeamCapabilityRouteGuard } = await import('./useTeamPermissions');
    renderHook(() =>
      useTeamCapabilityRouteGuard('/teams/team-abc/schemas', 'team-abc', CAP_CONFIG_WRITE),
    );

    await waitFor(() => {
      expect(fetchTeamPermissionsMeMock).toHaveBeenCalled();
    });
    expect(replaceMock).not.toHaveBeenCalled();
  });
});

describe('useTeamCapabilityTabGuard', () => {
  beforeEach(() => {
    replaceMock.mockReset();
    fetchTeamPermissionsMeMock.mockReset();
    useAppSessionMock.mockReturnValue(sessionFixture());
  });

  it('redirects off a guarded tab when the user lacks write', async () => {
    fetchTeamPermissionsMeMock.mockResolvedValue({
      capabilities: ['documents.read', 'config.read'],
      permission_group_ids: ['viewer'],
      persona: 'viewer',
    });
    const { useTeamCapabilityTabGuard } = await import('./useTeamPermissions');
    renderHook(() =>
      useTeamCapabilityTabGuard(
        'team-abc',
        'case-create',
        'case-create',
        '/teams/team-abc/cases',
        CAP_DOCUMENTS_WRITE,
      ),
    );

    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith('/teams/team-abc/cases');
    });
  });

  it('does not redirect when tab is not guarded', async () => {
    fetchTeamPermissionsMeMock.mockResolvedValue({
      capabilities: ['documents.read'],
      permission_group_ids: ['viewer'],
      persona: 'viewer',
    });
    const { useTeamCapabilityTabGuard } = await import('./useTeamPermissions');
    renderHook(() =>
      useTeamCapabilityTabGuard(
        'team-abc',
        'cases',
        'case-create',
        '/teams/team-abc/cases',
        CAP_DOCUMENTS_WRITE,
      ),
    );

    await waitFor(() => {
      expect(fetchTeamPermissionsMeMock).toHaveBeenCalled();
    });
    expect(replaceMock).not.toHaveBeenCalled();
  });
});
