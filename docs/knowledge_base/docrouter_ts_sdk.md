# DocRouter TypeScript SDK Installation and Usage Guide

## Overview

The DocRouter TypeScript SDK provides type-safe access to the DocRouter API, enabling developers to integrate document processing, OCR, LLM operations, knowledge bases, forms, schemas, and team management into their applications. The SDK supports both Node.js and browser environments with comprehensive TypeScript support.

## Installation

### Prerequisites

- **Node.js 16+** (for Node.js usage)
- **TypeScript 4.9+** (recommended for type safety)
- **DocRouter API access** with appropriate tokens

### Install the Package

```bash
npm install @docrouter/sdk
```

### TypeScript Configuration

For optimal TypeScript support, ensure your `tsconfig.json` includes:

```json
{
  "compilerOptions": {
    "target": "ES2020",
    "module": "ESNext",
    "moduleResolution": "node",
    "strict": true,
    "esModuleInterop": true,
    "skipLibCheck": true,
    "forceConsistentCasingInFileNames": true
  }
}
```

## Authentication Methods

The SDK supports two main authentication strategies:

### 1. Account Token (Server-to-Server)

Use `DocRouterAccount` for account-level operations with account tokens:

```typescript
import { DocRouterAccount } from '@docrouter/sdk';

const client = new DocRouterAccount({
  baseURL: 'https://app.docrouter.ai/fastapi',
  accountToken: 'your-account-token-here'
});
```

**Use cases:**
- Server-to-server applications
- Team management
- Token creation and management
- User management
- Account-level LLM operations

### 2. Team Token

Use `DocRouterTeam` for team-scoped operations:

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-team-token-here',
  teamId: 'team-123'
});
```

**Use cases:**
- Document processing within a team
- OCR operations
- LLM operations
- Tag, prompt, schema, and form management
- Knowledge base operations
- Payment and subscription management

**Note**: The team ID can be resolved from the token using `DocRouterAccount.getTeamFromToken()`.

## Quick Start Examples

### Basic Account Operations

```typescript
import { DocRouterAccount } from '@docrouter/sdk';

const client = new DocRouterAccount({
  baseURL: 'https://app.docrouter.ai/fastapi',
  accountToken: 'your-account-token'
});

// List teams
const teams = await client.listTeams();

// Get team from token
const teamInfo = await client.getTeamFromToken('team-token');

// Create team token
const token = await client.createTeamToken({
  name: 'My App Token',
  lifetime: 86400 // 24 hours
}, 'team-123');
```

### Document Processing

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-team-token',
  teamId: 'team-123'
});

// Upload documents (content should be base64 encoded)
const result = await client.uploadDocuments({
  documents: [
    {
      name: 'document.pdf',
      content: base64Content, // Base64 string or data URL
      tag_ids: ['tag-1', 'tag-2'],
      metadata: { category: 'invoice' }
    }
  ]
});

// List documents with filtering
const documents = await client.listDocuments({
  skip: 0,
  limit: 10,
  tagIds: 'tag-1,tag-2',
  nameSearch: 'invoice',
  metadataSearch: 'category=invoice'
});

// Get document details and content
const document = await client.getDocument({
  documentId: 'doc-123',
  fileType: 'pdf' // or 'original'
});

// Update document metadata
await client.updateDocument({
  documentId: 'doc-123',
  documentName: 'Updated Document Name',
  tagIds: ['tag-1', 'tag-2'],
  metadata: { category: 'updated' }
});

// Delete document
await client.deleteDocument({
  documentId: 'doc-123'
});
```

## API Reference

### DocRouterAccount Client

The `DocRouterAccount` client provides account-level operations:

```typescript
const client = new DocRouterAccount({
  baseURL: 'https://app.docrouter.ai/fastapi',
  accountToken: 'your-account-token'
});
```

#### Team Management

```typescript
// List teams with optional filters
const teams = await client.listTeams({
  userId: 'user-123',
  teamId: 'team-123',
  nameSearch: 'My Team',
  memberSearch: 'user@example.com',
  skip: 0,
  limit: 10
});

// Get team details
const team = await client.getTeam('team-123');

// Create new team
const newTeam = await client.createTeam({
  name: 'My Team',
  type: 'business' // or 'personal'
});

// Update team
await client.updateTeam('team-123', {
  name: 'Updated Name'
});

// Delete team
await client.deleteTeam('team-123');
```

#### Token Management

```typescript
// Create account token
const accountToken = await client.createAccountToken({
  name: 'My Account Token',
  lifetime: 86400 // seconds
});

// List account tokens
const tokens = await client.getAccountTokens();

// Delete account token
await client.deleteAccountToken('token-id');

// Create team token
const teamToken = await client.createTeamToken({
  name: 'My Team Token',
  lifetime: 86400
}, 'team-123');

// List team tokens
const teamTokens = await client.getTeamTokens('team-123');

// Delete team token
await client.deleteTeamToken('token-id', 'team-123');

// Get team from token
const teamInfo = await client.getTeamFromToken('team-token');
```

#### User Management

```typescript
// List users with optional filters
const users = await client.listUsers({
  skip: 0,
  limit: 10,
  team_id: 'team-123',
  user_id: 'user-123',
  search_name: 'John'
});

// Get user details
const user = await client.getUser('user-123');

// Create user
const newUser = await client.createUser({
  email: 'user@example.com',
  name: 'John Doe'
});

// Update user
await client.updateUser('user-123', {
  name: 'John Smith'
});

// Delete user
await client.deleteUser('user-123');
```

#### Email Verification

```typescript
// Send verification email
await client.sendVerificationEmail('user-123');

// Send registration verification email
await client.sendRegistrationVerificationEmail('user-123');

// Verify email with token
await client.verifyEmail('verification-token');
```

#### AWS Configuration

```typescript
// Create AWS config
const awsConfig = await client.createAWSConfig({
  access_key_id: 'key',
  secret_access_key: 'secret',
  region: 'us-east-1'
});

// Get AWS config
const config = await client.getAWSConfig();

// Delete AWS config
await client.deleteAWSConfig();
```

#### Invitations

```typescript
// Create invitation
const invitation = await client.createInvitation({
  email: 'user@example.com',
  team_id: 'team-123',
  role: 'member'
});

// List invitations
const invitations = await client.getInvitations({
  skip: 0,
  limit: 10
});

// Get invitation by token
const inv = await client.getInvitation('invitation-token');

// Accept invitation
await client.acceptInvitation('invitation-token', {
  name: 'John Doe'
});
```

#### LLM Operations (Account Level)

```typescript
// List LLM models
const models = await client.listLLMModels({
  providerName: 'openai',
  providerEnabled: true,
  llmEnabled: true
});

// List LLM providers
const providers = await client.listLLMProviders();

// Set LLM provider config
await client.setLLMProviderConfig('openai', {
  api_key: 'key',
  enabled: true
});

// Run LLM chat
const response = await client.runLLMChat({
  messages: [
    { role: 'user', content: 'Hello' }
  ],
  model: 'gpt-4'
});

// Run LLM chat with streaming
await client.runLLMChatStream(
  {
    messages: [{ role: 'user', content: 'Hello' }],
    model: 'gpt-4'
  },
  (chunk) => {
    console.log('Chunk:', chunk);
  },
  (error) => {
    console.error('Error:', error);
  }
);

// Test embedding model
const testResult = await client.testEmbeddingModel({
  model: 'text-embedding-ada-002',
  text: 'Test text'
});
```

#### Payment and Subscription Management (Account Level)

```typescript
// Get customer portal
const portal = await client.getCustomerPortal('team-123');

// Get subscription
const subscription = await client.getSubscription('team-123');

// Activate subscription
await client.activateSubscription('team-123');

// Cancel subscription
await client.cancelSubscription('team-123');

// Get current usage
const usage = await client.getCurrentUsage('team-123');

// Add credits
await client.addCredits('team-123', 1000);

// Get credit config
const creditConfig = await client.getCreditConfig('team-123');

// Purchase credits
const purchase = await client.purchaseCredits('team-123', {
  credits: 1000,
  success_url: 'https://example.com/success',
  cancel_url: 'https://example.com/cancel'
});

// Get usage range
const usageRange = await client.getUsageRange('team-123', {
  start_date: '2024-01-01',
  end_date: '2024-01-31'
});

// Create checkout session
const checkout = await client.createCheckoutSession('team-123', 'plan-id');
```

### DocRouterTeam Client

The `DocRouterTeam` client provides team-scoped operations:

```typescript
const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-team-token',
  teamId: 'team-123'
});
```

#### Document Management

```typescript
// Upload documents
const uploadResult = await client.uploadDocuments({
  documents: [
    {
      name: 'invoice.pdf',
      content: base64Content, // Base64 string or data URL
      tag_ids: ['tag-1'],
      metadata: { category: 'invoice' }
    }
  ]
});

// List documents with filtering
const documents = await client.listDocuments({
  skip: 0,
  limit: 10,
  tagIds: 'tag-1,tag-2',
  nameSearch: 'invoice',
  metadataSearch: 'category=invoice'
});

// Get document details and content
const document = await client.getDocument({
  documentId: 'doc-123',
  fileType: 'pdf' // or 'original'
});

// Update document metadata
await client.updateDocument({
  documentId: 'doc-123',
  documentName: 'Updated Name',
  tagIds: ['tag-1'],
  metadata: { category: 'updated' }
});

// Delete document
await client.deleteDocument({
  documentId: 'doc-123'
});
```

#### OCR Operations

```typescript
// Get OCR blocks (structured text data)
const ocrBlocks = await client.getOCRBlocks({
  documentId: 'doc-123'
});

// Get OCR text (plain text)
const ocrText = await client.getOCRText({
  documentId: 'doc-123',
  pageNum: 1 // Optional: specific page number
});

// Get OCR metadata
const ocrMetadata = await client.getOCRMetadata({
  documentId: 'doc-123'
});
```

#### LLM Operations

```typescript
// Run LLM on document
const llmResult = await client.runLLM({
  documentId: 'doc-123',
  promptRevId: 'prompt-123',
  force: false // Force re-extraction
});

// Get LLM result
const result = await client.getLLMResult({
  documentId: 'doc-123',
  promptRevId: 'prompt-123',
  promptRevIdFallback: false // Fall back to the latest available result for this prompt
});

// Stable lookup by promptId: returns the latest available result for the
// prompt regardless of version (promptRevId/fallback are ignored).
const stableResult = await client.getLLMResult({
  documentId: 'doc-123',
  promptId: 'xyz789'
});

// Update LLM result
await client.updateLLMResult({
  documentId: 'doc-123',
  promptId: 'prompt-123',
  result: { key: 'value' },
  isVerified: false
});

// Delete LLM result
await client.deleteLLMResult({
  documentId: 'doc-123',
  promptId: 'prompt-123'
});

// Download all LLM results
const results = await client.downloadAllLLMResults({
  documentId: 'doc-123'
});

// Run LLM chat
const chatResponse = await client.runLLMChat({
  messages: [
    { role: 'user', content: 'Extract key information' }
  ],
  model: 'gpt-4',
  temperature: 0.7,
  max_tokens: 1000
});

// Run LLM chat with streaming
await client.runLLMChatStream(
  {
    messages: [{ role: 'user', content: 'Hello' }],
    model: 'gpt-4'
  },
  (chunk) => {
    console.log('Chunk:', chunk);
  },
  (error) => {
    console.error('Error:', error);
  },
  abortSignal // Optional AbortSignal
);

// List LLM models
const models = await client.listLLMModels();
```

#### Tag Management

```typescript
// Create tag
const tag = await client.createTag({
  tag: {
    name: 'invoice',
    color: '#ff0000',
    description: 'Invoice documents'
  }
});

// Get tag details
const tagDetails = await client.getTag({
  tagId: 'tag-123'
});

// List tags with optional search
const tags = await client.listTags({
  skip: 0,
  limit: 20,
  nameSearch: 'invoice'
});

// Update tag
await client.updateTag({
  tagId: 'tag-123',
  tag: {
    name: 'Updated Tag Name',
    color: '#00ff00'
  }
});

// Delete tag
await client.deleteTag({
  tagId: 'tag-123'
});
```

#### Prompt Management

```typescript
// Create prompt
const prompt = await client.createPrompt({
  prompt: {
    name: 'Invoice Extraction',
    content: 'Extract invoice number, date, and total amount',
    schema_id: 'schema-123',
    schema_version: 1,
    tag_ids: ['tag-1'],
    model: 'gpt-4o-mini',
    knowledge: { knowledge_base_id: 'kb-123', same_case: false } // Optional: what the model may search
  }
});

// List prompts with optional filters
const prompts = await client.listPrompts({
  skip: 0,
  limit: 10,
  document_id: 'doc-123',
  tag_ids: 'tag-1,tag-2',
  nameSearch: 'invoice'
});

// Get prompt details
const promptDetails = await client.getPrompt({
  promptRevId: 'prompt-rev-123'
});

// Update prompt
await client.updatePrompt({
  promptId: 'prompt-123',
  prompt: {
    name: 'Updated Prompt',
    content: 'Updated content',
    schema_id: 'schema-123',
    schema_version: 1,
    tag_ids: ['tag-1'],
    model: 'gpt-4o-mini'
  }
});

// Delete prompt
await client.deletePrompt({
  promptId: 'prompt-123'
});

// List prompt versions
const versions = await client.listPromptVersions({
  promptId: 'prompt-123'
});
```

#### Schema Management

```typescript
// Create schema
const schema = await client.createSchema({
  name: 'Invoice Schema',
  response_format: {
    type: 'json_schema',
    json_schema: {
      name: 'invoice_extraction',
      schema: {
        type: 'object',
        properties: {
          invoice_date: { type: 'string', description: 'invoice date' }
        },
        required: ['invoice_date'],
        additionalProperties: false
      },
      strict: true
    }
  }
});

// List schemas with optional search
const schemas = await client.listSchemas({
  skip: 0,
  limit: 10,
  nameSearch: 'invoice'
});

// Get schema details
const schemaDetails = await client.getSchema({
  schemaRevId: 'schema-rev-123'
});

// Update schema
await client.updateSchema({
  schemaId: 'schema-123',
  schema: {
    name: 'Updated Schema',
    response_format: { /* ... */ }
  }
});

// Delete schema
await client.deleteSchema({
  schemaId: 'schema-123'
});

// Validate data against schema
const validation = await client.validateAgainstSchema({
  schemaRevId: 'schema-rev-123',
  data: { invoice_date: '2024-01-01' }
});

// List schema versions
const versions = await client.listSchemaVersions({
  schemaId: 'schema-123'
});
```

#### Form Management

```typescript
// Create form
const form = await client.createForm({
  name: 'Invoice Form',
  response_format: {
    type: 'formio',
    formio: {
      json_formio: [
        {
          type: 'textfield',
          key: 'invoice_number',
          label: 'Invoice Number',
          input: true
        }
      ],
      json_formio_mapping: {
        invoice_number: {
          sources: [
            {
              promptId: 'prompt-123',
              schemaFieldPath: 'invoice_number'
            }
          ],
          mappingType: 'direct'
        }
      }
    }
  }
});

// List forms with optional tag filter
const forms = await client.listForms({
  skip: 0,
  limit: 10,
  tag_ids: 'tag-1,tag-2'
});

// Get form details
const formDetails = await client.getForm({
  formRevId: 'form-rev-123'
});

// Update form
await client.updateForm({
  formId: 'form-123',
  form: {
    name: 'Updated Form',
    response_format: { /* ... */ }
  }
});

// Delete form
await client.deleteForm({
  formId: 'form-123'
});

// List form versions
const versions = await client.listFormVersions({
  formId: 'form-123'
});

// Submit form
const submission = await client.submitForm({
  documentId: 'doc-123',
  formRevId: 'form-rev-123',
  submission_data: {
    invoice_number: 'INV-123'
  },
  submitted_by: 'user@example.com'
});

// Get form submission
const formSubmission = await client.getFormSubmission({
  documentId: 'doc-123',
  formRevId: 'form-rev-123'
});

// Delete form submission
await client.deleteFormSubmission({
  documentId: 'doc-123',
  formRevId: 'form-rev-123'
});
```

#### Knowledge Bases

A knowledge base is a saved scope over the team's one index: its documents are found by tags,
cases, documents and metadata, and indexed when a search prepares them (or kept indexed by a kept
tag). Chat is stateless: send the whole conversation each time.

```typescript
// Create a knowledge base: a saved scope (tag_ids is a shorthand for scope.tag_ids)
const kb = await client.createKnowledgeBase({
  kb: {
    name: 'Policies',
    description: 'Policy documents',
    scope: { tag_ids: ['tag-1'], filter: { metadata: { state: 'MA' } } },
    system_prompt: 'Answer from the policies only.',
  },
});

// List, read, update (tag_ids replaces the scope's tags), delete
const kbs = await client.listKnowledgeBases({ skip: 0, limit: 10, name_search: 'polic' });
await client.updateKnowledgeBase({ kbId: kb.kb_id, update: { tag_ids: ['tag-2'] } });
await client.deleteKnowledgeBase({ kbId: kb.kb_id });

// How much of it is indexed, and index the rest (asks for confirm above the team's OCR allowance)
const coverage = await client.knowledgeBaseCoverage(kb.kb_id);
const prepared = await client.prepareKnowledgeBase(kb.kb_id);
if (prepared.status === 'confirmation_required') await client.prepareKnowledgeBase(kb.kb_id, true);

// The documents its scope matches, with their index state (or any scope's: listKnowledgeDocuments)
const docs = await client.listKnowledgeBaseDocuments(kb.kb_id, { states: ['failed'], limit: 50 });

// Search a knowledge base, or any scope
const hits = await client.searchKnowledgeBase(kb.kb_id, { query: 'water damage deductible', top_k: 5 });
const inCase = await client.searchKnowledge({ query: 'deductible', scope: { case_ids: ['CASE-1'] } });

// Chat (streamed), over a knowledge base or a scope
await client.chatKnowledgeStream(
  { messages: [{ role: 'user', content: 'What is the deductible?' }] },
  (event) => {
    if (event.chunk) process.stdout.write(event.chunk);
    if (event.done && event.sources) console.log(event.sources);
  },
  undefined,
  undefined,
  kb.kb_id,
);

// A document's index and its passages, and the kept tags (team admins)
const index = await client.getDocumentIndex('doc-123');
const passages = await client.getDocumentPassages('doc-123', { skip: 0, limit: 50 });
await client.setKeptTags([{ tag_id: 'tag-1', page_limit: 5000 }]);
```

#### Payment and Subscription Management (Team Level)

```typescript
// Get customer portal
const portal = await client.getCustomerPortal();

// Get subscription
const subscription = await client.getSubscription();

// Activate subscription
await client.activateSubscription();

// Cancel subscription
await client.cancelSubscription();

// Get current usage
const usage = await client.getCurrentUsage();

// Add credits
await client.addCredits(1000);

// Get credit config
const creditConfig = await client.getCreditConfig();

// Purchase credits
const purchase = await client.purchaseCredits({
  credits: 1000,
  success_url: 'https://example.com/success',
  cancel_url: 'https://example.com/cancel'
});

// Get usage range
const usageRange = await client.getUsageRange({
  start_date: '2024-01-01',
  end_date: '2024-01-31'
});

// Create checkout session
const checkout = await client.createCheckoutSession('plan-id');
```

## Error Handling

The SDK provides comprehensive error handling with retry logic and authentication callbacks:

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-team-token',
  teamId: 'team-123',
  timeout: 30000, // 30 seconds
  retries: 3,
  onAuthError: (error) => {
    console.error('Authentication error:', error);
    // Handle token refresh or re-authentication
  }
});

try {
  const documents = await client.listDocuments();
} catch (error) {
  if (error.status === 401) {
    // Handle authentication error
    console.error('Unauthorized access');
  } else if (error.status === 429) {
    // Handle rate limiting
    console.error('Rate limited, retrying...');
  } else {
    // Handle other errors
    console.error('API error:', error.message);
  }
}
```

## Streaming Support

The SDK supports real-time streaming for LLM operations:

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-team-token',
  teamId: 'team-123'
});

// Stream LLM responses
const abortController = new AbortController();

await client.runLLMChatStream(
  {
    messages: [
      { role: 'user', content: 'Analyze this document step by step' }
    ],
    model: 'gpt-4'
  },
  (chunk) => {
    // Handle each chunk of the response
    console.log('Chunk received:', chunk);
    
    // You can abort the stream if needed
    if (shouldAbort) {
      abortController.abort();
    }
  },
  (error) => {
    // Handle stream errors
    console.error('Stream error:', error);
  },
  abortController.signal
);
```

## Browser Usage

The SDK works in browser environments with proper polyfills:

```typescript
// In a browser environment
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-jwt-token',
  teamId: 'your-team-id'
});

// File upload from browser
const fileInput = document.getElementById('fileInput') as HTMLInputElement;
const file = fileInput.files[0];

if (file) {
  // Convert file to base64
  const reader = new FileReader();
  reader.onload = async () => {
    const base64Content = reader.result as string;
    
    const result = await client.uploadDocuments({
      documents: [
        {
          name: file.name,
          content: base64Content,
          metadata: { source: 'browser' }
        }
      ]
    });
  };
  reader.readAsDataURL(file);
}
```

## Advanced Configuration

### Custom HTTP Client Configuration

You can provide custom configuration for the underlying HTTP client:

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: 'https://app.docrouter.ai/fastapi',
  teamToken: 'your-team-token',
  teamId: 'team-123',
  timeout: 30000, // 30 seconds
  retries: 3,
  onAuthError: (error) => {
    // Handle authentication errors
  }
});
```

### Environment-Specific Configuration

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const config = {
  development: {
    baseURL: 'http://localhost:8000',
    teamToken: process.env.DOCROUTER_DEV_TOKEN!,
    teamId: process.env.DOCROUTER_DEV_TEAM_ID!
  },
  production: {
    baseURL: 'https://app.docrouter.ai/fastapi',
    teamToken: process.env.DOCROUTER_PROD_TOKEN!,
    teamId: process.env.DOCROUTER_PROD_TEAM_ID!
  }
};

const environment = process.env.NODE_ENV || 'development';
const client = new DocRouterTeam(config[environment]);
```

### Token Updates

You can update the token for an existing client:

```typescript
// Update team token
client.updateToken('new-team-token');

// For account client
accountClient.updateToken('new-account-token');
```

## Best Practices

### 1. Error Handling

Always implement proper error handling:

```typescript
try {
  const result = await client.uploadDocuments(params);
  return result;
} catch (error) {
  if (error.status === 401) {
    // Handle authentication
    throw new Error('Authentication failed');
  } else if (error.status === 429) {
    // Handle rate limiting
    await new Promise(resolve => setTimeout(resolve, 1000));
    return client.uploadDocuments(params); // Retry
  } else {
    // Handle other errors
    throw new Error(`API error: ${error.message}`);
  }
}
```

### 2. Type Safety

Leverage TypeScript for type safety:

```typescript
import { DocRouterTeam, UploadDocumentsResponse } from '@docrouter/sdk';

const client = new DocRouterTeam(config);

// Type-safe response
const result: UploadDocumentsResponse = await client.uploadDocuments({
  documents: [
    {
      name: 'document.pdf',
      content: base64Content
    }
  ]
});
```

### 3. Resource Management

Properly manage resources and connections:

```typescript
class DocumentService {
  private client: DocRouterTeam;
  
  constructor(config: DocRouterTeamConfig) {
    this.client = new DocRouterTeam(config);
  }
  
  async uploadDocument(file: File): Promise<Document> {
    const base64Content = await this.fileToBase64(file);
    
    const result = await this.client.uploadDocuments({
      documents: [{
        name: file.name,
        content: base64Content
      }]
    });
    
    return result.documents[0];
  }
  
  private async fileToBase64(file: File): Promise<string> {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result as string);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  }
}
```

### 4. Environment Variables

Use environment variables for configuration:

```typescript
import { DocRouterTeam } from '@docrouter/sdk';

const client = new DocRouterTeam({
  baseURL: process.env.DOCROUTER_API_URL || 'https://app.docrouter.ai/fastapi',
  teamToken: process.env.DOCROUTER_TEAM_TOKEN!,
  teamId: process.env.DOCROUTER_TEAM_ID!
});
```

## Troubleshooting

### Common Issues

#### 1. Authentication Errors

**Problem**: 401 Unauthorized errors

**Solutions:**
- Verify your token is valid and not expired
- Check that you're using the correct token type for your client
- Ensure the team ID is correct for `DocRouterTeam`
- Use `getTeamFromToken()` to resolve team ID from token

#### 2. TypeScript Errors

**Problem**: Type errors or missing types

**Solutions:**
- Ensure you're using TypeScript 4.9+
- Check that all imports are correct
- Verify your `tsconfig.json` configuration

#### 3. Network Errors

**Problem**: Connection timeouts or network errors

**Solutions:**
- Check your network connection
- Verify the API URL is correct (`https://app.docrouter.ai/fastapi`)
- Increase timeout values if needed
- Check for firewall or proxy issues

#### 4. Rate Limiting

**Problem**: 429 Too Many Requests errors

**Solutions:**
- Implement exponential backoff
- Reduce request frequency
- Use streaming for large operations
- Contact support for rate limit increases

## Package Information

- **Package Name**: `@docrouter/sdk`
- **Current Version**: 1.0.0
- **Node.js Requirement**: >=16.0.0
- **TypeScript Requirement**: >=4.9.0
- **License**: MIT
- **Repository**: https://github.com/analytiq/doc-router

### Dependencies

- **axios**: HTTP client for API requests
- **bson**: BSON serialization
- **jsonwebtoken**: JWT handling
- **mongodb**: MongoDB client

### Development Dependencies

- **Jest**: Testing framework
- **ESLint**: Code linting
- **tsup**: Build tool
- **TypeScript**: Type definitions and compilation

## Support and Resources

### Getting Help

1. **Check the API documentation** for detailed endpoint information
2. **Review the examples** in the package repository
3. **Check the troubleshooting section** above
4. **Contact support** for API-specific issues

### Package Management

```bash
# Update to latest version
npm update @docrouter/sdk

# Check current version
npm list @docrouter/sdk

# Install specific version
npm install @docrouter/sdk@1.0.0
```

### Development

For developers working on the SDK:

```bash
# Clone the repository
git clone https://github.com/analytiq/doc-router
cd packages/typescript/sdk

# Install dependencies
npm install

# Build the package
npm run build

# Run tests
npm run test:all

# Development mode
npm run dev
```

The DocRouter TypeScript SDK provides a powerful, type-safe way to integrate DocRouter's document processing capabilities into your applications. With comprehensive API coverage, streaming support, knowledge base integration, and excellent TypeScript integration, it's the ideal choice for building document processing applications.
