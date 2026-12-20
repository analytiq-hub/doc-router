import { DocRouterAccount, DocRouterTeam } from '../../src';

describe('SDK Functionality Tests', () => {
  describe('Client Instantiation', () => {
    test('DocRouterAccount should be constructible', () => {
      const client = new DocRouterAccount({
        baseURL: 'https://api.example.com',
        accountToken: 'test-token'
      });
      expect(client).toBeDefined();
    });

    test('DocRouterAccount should expose account-level APIs', () => {
      const client = new DocRouterAccount({
        baseURL: 'https://api.example.com',
        accountToken: 'account-token'
      });

      expect(typeof client.listTeams).toBe('function');
      expect(typeof client.createTeam).toBe('function');
      expect(typeof client.listLLMModels).toBe('function');
      expect(typeof client.listLLMProviders).toBe('function');
      expect(typeof client.createAccountToken).toBe('function');
      expect(typeof client.listUsers).toBe('function');
    });

    test('DocRouterTeam should create team-scoped API modules', () => {
      const client = new DocRouterTeam({
        baseURL: 'https://api.example.com',
        teamToken: 'team-token',
        teamId: 'team-123'
      });

      expect(client.teamId).toBe('team-123');
      // flattened API surface
      expect(typeof client.uploadDocuments).toBe('function');
      expect(typeof client.listDocuments).toBe('function');
      expect(typeof client.getDocument).toBe('function');
      expect(typeof client.updateDocument).toBe('function');
      expect(typeof client.deleteDocument).toBe('function');
      expect(typeof client.getOCRBlocks).toBe('function');
      expect(typeof client.getOCRText).toBe('function');
      expect(typeof client.getOCRMetadata).toBe('function');
      expect(typeof client.getOCRExportMarkdown).toBe('function');
      expect(typeof client.getOCRExportHtml).toBe('function');
      expect(typeof client.getOCRExportTablesXlsx).toBe('function');
      expect(typeof client.runLLM).toBe('function');
      expect(typeof client.getLLMResult).toBe('function');
      expect(typeof client.updateLLMResult).toBe('function');
      expect(typeof client.deleteLLMResult).toBe('function');
      expect(typeof client.downloadAllLLMResults).toBe('function');
      expect(typeof client.createTag).toBe('function');
      expect(typeof client.getTag).toBe('function');
      expect(typeof client.listTags).toBe('function');
      expect(typeof client.updateTag).toBe('function');
      expect(typeof client.deleteTag).toBe('function');
    });
  });

  describe('Token Management', () => {
    // DocRouter removed

    test('should update tokens on DocRouterAccount', () => {
      const client = new DocRouterAccount({
        baseURL: 'https://api.example.com',
        accountToken: 'initial-token'
      });

      client.updateToken('new-token');
      expect(client).toBeDefined();
    });

    test('should update tokens on DocRouterTeam', () => {
      const client = new DocRouterTeam({
        baseURL: 'https://api.example.com',
        teamToken: 'initial-token',
        teamId: 'team-123'
      });

      client.updateToken('new-token');
      expect(client).toBeDefined();
    });

    // DocRouter removed
  });

  describe('API Module Methods', () => {
    test('DocRouterAccount teams methods should exist', () => {
      const client = new DocRouterAccount({
        baseURL: 'https://api.example.com',
        accountToken: 'test-token'
      });
      expect(typeof client.listTeams).toBe('function');
      expect(typeof client.getTeam).toBe('function');
      expect(typeof client.createTeam).toBe('function');
      expect(typeof client.updateTeam).toBe('function');
      expect(typeof client.deleteTeam).toBe('function');
    });

    // DocRouter removed

    // DocRouter removed

    test('account token methods should exist', () => {
      const client = new DocRouterAccount({
        baseURL: 'https://api.example.com',
        accountToken: 'test-token'
      });

      expect(typeof client.getAccountTokens).toBe('function');
      expect(typeof client.createTeamToken).toBe('function');
      expect(typeof client.deleteAccountToken).toBe('function');
      expect(typeof client.deleteTeamToken).toBe('function');
    });

    test('account user methods should exist', () => {
      const client = new DocRouterAccount({
        baseURL: 'https://api.example.com',
        accountToken: 'test-token'
      });

      expect(typeof client.listUsers).toBe('function');
      expect(typeof client.getUser).toBe('function');
      expect(typeof client.createUser).toBe('function');
      expect(typeof client.updateUser).toBe('function');
      expect(typeof client.deleteUser).toBe('function');
    });
  });

  describe('Configuration', () => {
    // DocRouter removed

    // DocRouter removed

    // DocRouter removed
  });
});
