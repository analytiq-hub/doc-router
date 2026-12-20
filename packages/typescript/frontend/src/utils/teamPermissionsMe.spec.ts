import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();

vi.mock('@/utils/api', () => ({
  apiClient: {
    get: (...args: unknown[]) => getMock(...args),
  },
}));

describe('fetchTeamPermissionsMe', () => {
  beforeEach(() => {
    getMock.mockReset();
    vi.resetModules();
  });

  afterEach(() => {
    vi.resetModules();
  });

  it('calls permissions/me with the session cookie only (no Bearer token)', async () => {
    getMock.mockResolvedValue({
      data: {
        capabilities: ['config.read'],
        permission_group_ids: ['viewer'],
        persona: 'viewer',
      },
    });
    const { fetchTeamPermissionsMe } = await import('./teamPermissionsMe');
    const data = await fetchTeamPermissionsMe('team-1', 'user-1');
    expect(data.capabilities).toEqual(['config.read']);
    expect(getMock).toHaveBeenCalledWith('/v0/teams/team-1/permissions/me');
  });

  it('dedupes in-flight requests for the same team and user', async () => {
    let resolveGet: (value: unknown) => void = () => {};
    const pending = new Promise((resolve) => {
      resolveGet = resolve;
    });
    getMock.mockReturnValue(
      pending.then(() => ({
        data: {
          capabilities: ['documents.read'],
          permission_group_ids: ['viewer'],
          persona: 'viewer',
        },
      })),
    );

    const { fetchTeamPermissionsMe } = await import('./teamPermissionsMe');
    const first = fetchTeamPermissionsMe('team-2', 'same-user');
    const second = fetchTeamPermissionsMe('team-2', 'same-user');
    resolveGet(undefined);
    const [a, b] = await Promise.all([first, second]);
    expect(a).toEqual(b);
    expect(getMock).toHaveBeenCalledTimes(1);
  });

  it('does not dedupe when the user differs', async () => {
    getMock.mockResolvedValue({
      data: { capabilities: [], permission_group_ids: [], persona: null },
    });
    const { fetchTeamPermissionsMe } = await import('./teamPermissionsMe');
    await fetchTeamPermissionsMe('team-3', 'user-a');
    await fetchTeamPermissionsMe('team-3', 'user-b');
    expect(getMock).toHaveBeenCalledTimes(2);
  });
});
