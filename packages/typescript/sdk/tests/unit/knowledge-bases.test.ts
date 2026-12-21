import { DocRouterTeam } from '../../src';
import { HttpClient } from '../../src/http-client';

// Knowledge bases are saved scopes over one index per team (docs/knowledge_base_scope_plan.md):
// each method calls its route with its body.
jest.mock('../../src/http-client');
const MockedHttpClient = HttpClient as jest.MockedClass<typeof HttpClient>;

describe('DocRouterTeam knowledge bases and the knowledge index', () => {
  let client: DocRouterTeam;
  let http: jest.Mocked<HttpClient>;
  const team = 'team-123';
  const base = `/v0/teams/${team}`;

  beforeEach(() => {
    jest.clearAllMocks();
    http = {
      get: jest.fn().mockResolvedValue({}),
      post: jest.fn().mockResolvedValue({}),
      put: jest.fn().mockResolvedValue({}),
      delete: jest.fn().mockResolvedValue({}),
      stream: jest.fn().mockResolvedValue(undefined),
      updateToken: jest.fn(),
    } as unknown as jest.Mocked<HttpClient>;
    MockedHttpClient.mockImplementation(() => http);
    client = new DocRouterTeam({ baseURL: 'https://api.example.com', teamToken: 't', teamId: team });
  });

  test('a knowledge base is created, listed, read, updated and deleted', async () => {
    const kb = { name: 'Policies', scope: { tag_ids: ['t1'] }, system_prompt: 'Be brief.' };
    await client.createKnowledgeBase({ kb });
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge-bases`, kb);

    await client.listKnowledgeBases({ skip: 10, limit: 5, name_search: 'pol' });
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge-bases`, { params: { skip: 10, limit: 5, name_search: 'pol' } });

    await client.getKnowledgeBase({ kbId: 'kb1' });
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1`);

    await client.updateKnowledgeBase({ kbId: 'kb1', update: { tag_ids: ['t2'] } });
    expect(http.put).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1`, { tag_ids: ['t2'] });

    await client.deleteKnowledgeBase({ kbId: 'kb1' });
    expect(http.delete).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1`);
  });

  test('a knowledge base is searched, covered and prepared by its scope', async () => {
    await client.searchKnowledgeBase('kb1', { query: 'deductible', top_k: 3 });
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1/search`, { query: 'deductible', top_k: 3 });
    await client.knowledgeBaseCoverage('kb1');
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1/coverage`);
    await client.prepareKnowledgeBase('kb1', true);
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1/prepare`, { confirm: true });
  });

  test('any scope is searched, covered and prepared', async () => {
    const scope = { case_ids: ['CASE-1'] };
    await client.searchKnowledge({ query: 'q', scope });
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/search`, { query: 'q', scope });
    await client.knowledgeCoverage(scope);
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/coverage`, { scope });
    await client.prepareKnowledge(scope);
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/prepare`, { scope, confirm: false });
  });

  test("a document's index is read and queued", async () => {
    await client.getDocumentIndex('d1');
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge/index/d1`);
    await client.indexDocument('d1', true);
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/index/d1`, {}, { params: { force: true } });
  });

  test("a scope's documents and a document's passages are listed", async () => {
    await client.listKnowledgeDocuments({ tag_ids: ['t1'] }, { states: ['failed'], limit: 20 });
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/documents`, { scope: { tag_ids: ['t1'] }, states: ['failed'], limit: 20 });
    await client.listKnowledgeBaseDocuments('kb1', { states: ['failed', 'indexing'], skip: 50 });
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge-bases/kb1/documents`, { params: { states: 'failed,indexing', skip: 50, limit: undefined } });
    await client.getDocumentPassages('d1', { skip: 10, limit: 5 });
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge/index/d1/passages`, { params: { skip: 10, limit: 5 } });
  });

  test('kept tags are read, previewed and set', async () => {
    await client.getKeptTags();
    expect(http.get).toHaveBeenCalledWith(`${base}/knowledge/kept-tags`);
    await client.previewKeptTag('t1', 100);
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/kept-tags/preview`, { tag_id: 't1', page_limit: 100 });
    await client.setKeptTags([{ tag_id: 't1', page_limit: 100 }], true);
    expect(http.put).toHaveBeenCalledWith(`${base}/knowledge/kept-tags`, { kept_tags: [{ tag_id: 't1', page_limit: 100 }], confirm: true });
  });

  test('chat sends the whole conversation, over a scope or a knowledge base', async () => {
    const onEvent = jest.fn();
    const request = { messages: [{ role: 'user' as const, content: 'When are claims paid?' }], scope: { tag_ids: ['t1'] } };
    await client.chatKnowledgeStream(request, onEvent);
    expect(http.stream).toHaveBeenCalledWith(`${base}/knowledge/chat`, { ...request, stream: true }, onEvent, undefined, undefined);
    await client.chatKnowledgeStream(request, onEvent, undefined, undefined, 'kb1');
    expect(http.stream).toHaveBeenLastCalledWith(`${base}/knowledge-bases/kb1/chat`, { ...request, stream: true }, onEvent, undefined, undefined);
    await client.chatKnowledge(request);
    expect(http.post).toHaveBeenCalledWith(`${base}/knowledge/chat`, { ...request, stream: false });
  });
});
