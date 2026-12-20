import { DocRouterTeam } from '../../src';
import { getTestDatabase, getBaseUrl, createTestFixtures } from '../setup/jest-setup';

describe('LLM Integration Tests', () => {
  let testFixtures: any;
  let client: DocRouterTeam;

  beforeEach(async () => {
    const testDb = getTestDatabase();
    const baseUrl = getBaseUrl();
    testFixtures = await createTestFixtures(testDb, baseUrl);

    client = new DocRouterTeam({
      baseURL: baseUrl,
      teamToken: testFixtures.member.token,
      teamId: testFixtures.team_id
    });
  });

  test('run/get/update/delete llm result', async () => {
    // This test assumes there is a document and a prompt available. In a full suite we would create them.
    // Here we just verify endpoints are callable and handle errors gracefully.
    await expect(client.runLLM({ documentId: 'nonexistent', promptRevId: 'nonexistent' })).rejects.toThrow();
  });

  test('listLLMModels - returns enabled model names', async () => {
    const response = await client.listLLMModels();
    
    expect(response).toBeDefined();
    expect(response.models).toBeDefined();
    expect(Array.isArray(response.models)).toBe(true);
    
    // Verify all items are strings (model names)
    if (response.models.length > 0) {
      response.models.forEach((model: string) => {
        expect(typeof model).toBe('string');
        expect(model.length).toBeGreaterThan(0);
      });
    }
  });
});


