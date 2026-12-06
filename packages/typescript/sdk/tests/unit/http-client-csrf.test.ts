import { HttpClient } from '../../src/http-client';

/** Phase 0 S3/S6: browsers authenticate with the session cookie and send X-Requested-With. */
describe('HttpClient CSRF header and cookie auth', () => {
  const originalFetch = global.fetch;
  let fetchMock: jest.Mock;

  beforeEach(() => {
    fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      body: { getReader: () => ({ read: async () => ({ done: true, value: undefined }), releaseLock: () => {} }) },
    });
    global.fetch = fetchMock as unknown as typeof fetch;
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  function axiosDefaults(client: HttpClient): Record<string, unknown> {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    return (client as any).axios.defaults.headers as Record<string, unknown>;
  }

  test('axios requests carry X-Requested-With and send cookies', () => {
    const client = new HttpClient({ baseURL: 'https://api.example.com' });
    expect(axiosDefaults(client)['X-Requested-With']).toBe('XMLHttpRequest');
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    expect((client as any).axios.defaults.withCredentials).toBe(true);
  });

  test.each(['stream', 'streamNdjson'] as const)(
    '%s without a token uses the cookie: no Authorization, credentials included',
    async (method) => {
      const client = new HttpClient({ baseURL: 'https://api.example.com', tokenProvider: async () => '' });
      await client[method]('/v0/x', { a: 1 }, () => {});
      const [, init] = fetchMock.mock.calls[0];
      expect(init.credentials).toBe('include');
      expect(init.headers['X-Requested-With']).toBe('XMLHttpRequest');
      expect(init.headers.Authorization).toBeUndefined();
    },
  );

  test.each(['stream', 'streamNdjson'] as const)('%s with a token sends Bearer', async (method) => {
    const client = new HttpClient({ baseURL: 'https://api.example.com', token: 'api-token' });
    await client[method]('/v0/x', {}, () => {});
    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers.Authorization).toBe('Bearer api-token');
  });
});
