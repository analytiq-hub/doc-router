import { DocRouterAccount, DocRouterTeam } from '../../src';
import { getTestDatabase, getBaseUrl, createTestFixtures } from '../setup/jest-setup';

describe('Authentication Integration Tests', () => {
  let testFixtures: any;

  beforeEach(async () => {
    const testDb = getTestDatabase();
    const baseUrl = getBaseUrl();

    // Create test users and tokens
    testFixtures = await createTestFixtures(testDb, baseUrl);
  });

  // DocRouter removed

  describe('DocRouterAccount (Account-level)', () => {
    test('should authenticate with account token', async () => {
      const client = new DocRouterAccount({
        baseURL: getBaseUrl(),
        accountToken: testFixtures.admin.account_token
      });

      const teams = await client.listTeams();
      expect(teams).toBeDefined();
      expect(Array.isArray(teams.teams)).toBe(true);
    });

    test('should create team tokens', async () => {
      const client = new DocRouterAccount({
        baseURL: getBaseUrl(),
        accountToken: testFixtures.admin.account_token
      });

      const token: any = await client.createTeamToken({
        name: 'Test Team Token',
        lifetime: 86400
      }, testFixtures.team_id);

      expect(token).toBeDefined();
      expect(token.name).toBe('Test Team Token');
    });

    test('should list account tokens', async () => {
      const client = new DocRouterAccount({
        baseURL: getBaseUrl(),
        accountToken: testFixtures.admin.account_token
      });

      const accountTokens = await client.getAccountTokens();
      expect(accountTokens).toBeDefined();
      expect(Array.isArray(accountTokens)).toBe(true);
    });
  });

  describe('DocRouterTeam (Team-scoped)', () => {
    test('should authenticate with team token', async () => {
      const client = new DocRouterTeam({
        baseURL: getBaseUrl(),
        teamToken: testFixtures.member.token,
        teamId: testFixtures.team_id
      });

      // Test team-scoped endpoint
      const documents = await client.listDocuments();
      expect(documents).toBeDefined();
    });

    test('should handle invalid team token', async () => {
      const client = new DocRouterTeam({
        baseURL: getBaseUrl(),
        teamToken: 'invalid_token',
        teamId: testFixtures.team_id,
        onAuthError: (error) => {
          expect(error.message).toContain('authentication');
        }
      });

      await expect(client.listDocuments()).rejects.toThrow();
    });

    test('should update token', async () => {
      const client = new DocRouterTeam({
        baseURL: getBaseUrl(),
        teamToken: testFixtures.member.token,
        teamId: testFixtures.team_id
      });

      // Update with a different member token (should be the same in this case)
      client.updateToken(testFixtures.member.token);
      
      // Should still work with new token
      const documents = await client.listDocuments();
      expect(documents).toBeDefined();
    });
  });

  describe('Permission Tests', () => {
    test('team admin (member) should have full access', async () => {
      const client = new DocRouterTeam({
        baseURL: getBaseUrl(),
        teamToken: testFixtures.member.token,
        teamId: testFixtures.team_id
      });

      // Team admin should be able to list documents
      const documents = await client.listDocuments();
      expect(documents).toBeDefined();
    });

    test('outsider should not have access', async () => {
      const client = new DocRouterTeam({
        baseURL: getBaseUrl(),
        teamToken: testFixtures.outsider.token,
        teamId: testFixtures.team_id,
        onAuthError: (error) => {
          expect(error.message).toContain('access');
        }
      });

      // Outsider should not be able to access team resources
      await expect(client.listDocuments()).rejects.toThrow();
    });
  });
});
