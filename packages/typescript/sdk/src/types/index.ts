// Core SDK types
export type JsonValue = string | number | boolean | null | JsonValue[] | { [key: string]: JsonValue };

// Flows
export * from './flows';

export interface DocRouterConfig {
  baseURL: string;
  token?: string;
  tokenProvider?: () => Promise<string>;
  timeout?: number;
  retries?: number;
  onAuthError?: (error: Error) => void;
}

export interface DocRouterAccountConfig {
  baseURL: string;
  accountToken: string;
  timeout?: number;
  retries?: number;
  onAuthError?: (error: Error) => void;
}

export interface DocRouterTeamConfig {
  baseURL: string;
  teamToken: string;
  teamId: string;
  timeout?: number;
  retries?: number;
  onAuthError?: (error: Error) => void;
}

export interface ApiError extends Error {
  status?: number;
  code?: string;
  details?: unknown;
}

// Auth types
export interface CreateTokenRequest {
  name: string;
  lifetime: number;
}

export interface AccessToken {
  id: string;
  user_id: string;
  team_id?: string;
  name: string;
  token: string;
  created_at: string;
  lifetime: number;
  /** Owner details, set when a team admin lists every member's tokens. */
  user_email?: string | null;
  user_name?: string | null;
}

export interface ListAccessTokensResponse {
  access_tokens: AccessToken[];
}

// Team types
export interface TeamMember {
  user_id: string;
  permission_group_ids: string[];
}

export type TeamType = 'individual' | 'business' | 'enterprise';

/** Textract AnalyzeDocument feature types (used when `mode` is `textract`). */
export interface TeamOcrTextractSettings {
  feature_types: string[];
}

/** Reserved for future Mistral OCR options; server uses `mistral-ocr-latest`. */
export type TeamOcrMistralSettings = Record<string, never>;

/** Mistral OCR via Vertex AI (region us-central1, model mistral-ocr-2505). Credentials from GCP cloud_config. */
export type TeamOcrMistralVertexSettings = Record<string, never>;

/** Reserved for future PyMuPDF OCR options; extraction is local embedded text only. */
export type TeamOcrPymupdfSettings = Record<string, never>;

export interface TeamOcrLlmSettings {
  provider: string | null;
  model: string | null;
}

export type OcrMode = 'textract' | 'mistral' | 'mistral_vertex' | 'llm' | 'pymupdf';

export interface TeamOcrConfig {
  mode: OcrMode;
  textract: TeamOcrTextractSettings;
  mistral: TeamOcrMistralSettings;
  mistral_vertex: TeamOcrMistralVertexSettings;
  pymupdf: TeamOcrPymupdfSettings;
  llm: TeamOcrLlmSettings;
}

/** Allowed values for team OCR UI (returned with each team). */
export interface TeamOcrCatalog {
  textract_feature_types: string[];
  modes: string[];
  /** False when Mistral OCR cannot run (Mistral provider off or no models enabled in llm_providers). */
  mistral_enabled?: boolean;
  /** False when GCP credentials are not configured in cloud_config. */
  mistral_vertex_enabled?: boolean;
  /** False without an S3 bucket (a local-disk install with no AWS_S3_BUCKET_NAME). */
  textract_enabled?: boolean;
}

export interface TokenTeamResponse {
  team_id: string | null;
  team_name: string | null;
  team_type: TeamType | null;
}

export type FlowLogLevel = 'ERROR' | 'INFO' | 'TRACE';

export interface Team {
  id: string;
  name: string;
  type: TeamType;
  members: TeamMember[];
  /** When true, ported/experimental flow credential kinds are listed and can be created. */
  experimental_features?: boolean;
  /** Flow execution trace verbosity (``run_data[].trace`` in the logs panel). */
  flow_log_level?: FlowLogLevel;
  ocr_config: TeamOcrConfig;
  ocr_catalog: TeamOcrCatalog;
  /** The knowledge base's settings, and what they offer. */
  kb_config: KbConfig;
  kb_catalog: KbCatalog;
  created_at: string;
  updated_at: string;
}

export interface CreateTeamRequest {
  name: string;
  type?: TeamType;
  experimental_features?: boolean;
  flow_log_level?: FlowLogLevel;
  /** Partial OCR config merged with defaults (same shape as TeamOcrConfig, nested partials allowed). */
  ocr_config?: Record<string, unknown>;
}

export interface UpdateTeamRequest {
  name?: string;
  type?: TeamType;
  members?: TeamMember[];
  experimental_features?: boolean;
  flow_log_level?: FlowLogLevel;
  ocr_config?: Record<string, unknown>;
  /** Partial knowledge base settings, merged over what is stored (not ``kept_tags``: see setKeptTags). */
  kb_config?: Partial<Omit<KbConfig, 'kept_tags'>> & Record<string, unknown>;
}

export interface ListTeamsResponse {
  teams: Team[];
  total_count: number;
  skip: number;
}

// Webhook types

export type WebhookEventType =
  | 'document.uploaded'
  | 'document.error'
  | 'llm.completed'
  | 'llm.error'
  | 'webhook.test';

export type WebhookAuthType = 'hmac' | 'header';

export interface WebhookEndpoint {
  id: string;
  name?: string | null;
  enabled: boolean;
  url: string | null;
  events: WebhookEventType[] | null;
  auth_type: WebhookAuthType;
  auth_header_name?: string | null;
  secret_set: boolean;
  secret_preview?: string | null;
  auth_header_set?: boolean | null;
  auth_header_preview?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  /** Present only once when the server auto-generated a secret on create or update. */
  generated_secret?: string | null;
}

export interface CreateWebhookParams {
  name?: string;
  enabled?: boolean;
  url: string;
  events?: WebhookEventType[];
  auth_type?: WebhookAuthType;
  auth_header_name?: string;
  auth_header_value?: string;
  secret?: string;
}

export interface UpdateWebhookParams {
  webhookId: string;
  name?: string;
  enabled?: boolean;
  url?: string;
  events?: WebhookEventType[];
  auth_type?: WebhookAuthType;
  auth_header_name?: string;
  auth_header_value?: string;
  secret?: string;
}

export interface WebhookDelivery {
  id: string;
  event_id: string;
  event_type: string;
  webhook_id?: string | null;
  status: string;
  attempts: number;
  max_attempts: number;
  document_id?: string | null;
  prompt_revid?: string | null;
  prompt_id?: string | null;
  prompt_version?: number | null;
  last_http_status?: number | null;
  last_error?: string | null;
  created_at: string;
  updated_at: string;
  next_attempt_at?: string | null;
}

/** Full delivery record from GET .../webhooks/deliveries/{id} (debugging; no secrets). */
export interface WebhookDeliveryDetail extends WebhookDelivery {
  team_id: string;
  payload: Record<string, unknown>;
  target_url?: string | null;
  auth_type?: string | null;
  auth_header_name?: string | null;
  /** Truncated preview when header auth is used. */
  auth_header_value?: string | null;
  last_response_text?: string | null;
  delivered_at?: string | null;
  failed_at?: string | null;
}

export interface ListWebhookDeliveriesParams {
  status?: string;
  event_type?: string;
  webhook_id?: string;
  skip?: number;
  limit?: number;
}

export interface ListWebhookDeliveriesResponse {
  deliveries: WebhookDelivery[];
  total_count: number;
  skip: number;
}

// Document types
export interface Document {
  id: string;
  pdf_id: string;
  document_name: string;
  upload_date: string;
  uploaded_by: string;
  state: string;
  tag_ids: string[];
  type: string;
  metadata: Record<string, string>;
  case_id?: string | null;
}

export interface UploadDocument {
  name: string;
  content: string; // Base64 encoded content (supports both plain base64 and data URLs)
  tag_ids?: string[]; // Optional list of tag IDs
  metadata?: Record<string, string>;
  case_id?: string;
}

/** One file for POST .../documents/multipart (raw bytes, no base64). */
export interface UploadDocumentMultipartPart {
  name: string;
  file: Blob;
  tag_ids?: string[];
  metadata?: Record<string, string>;
  case_id?: string;
}

export interface UploadDocumentsParams {
  documents: UploadDocument[];
}

export interface UploadedDocument {
  document_id: string;
  document_name: string;
  upload_date: string;
  uploaded_by: string;
  state: string;
  tag_ids: string[];
  type?: string;
  metadata: Record<string, string>;
  case_id?: string | null;
}

export interface UploadDocumentResponse {
  document: UploadedDocument;
}

export interface UploadDocumentsResponse {
  documents: UploadedDocument[];
}

export interface GetDocumentParams {
  documentId: string;
  fileType: string;
  /** If false, return only metadata (no file content). Default true for backward compatibility. */
  includeContent?: boolean;
}

export interface GetDocumentResponse {
  id: string;
  pdf_id: string;
  document_name: string;
  upload_date: string;
  uploaded_by: string;
  state: string;
  tag_ids: string[];
  type: string | null;
  metadata: Record<string, string>;
  /** Present when includeContent is true (default); null when includeContent is false. */
  content: ArrayBuffer | null;
}

export interface UpdateDocumentParams {
  documentId: string;
  documentName?: string;
  tagIds?: string[];
  metadata?: Record<string, string>;
  caseId?: string | null;
}

export interface DeleteDocumentParams {
  documentId: string;
}

export interface ListDocumentsParams {
  skip?: number;
  limit?: number;
  tagIds?: string;
  nameSearch?: string;
  metadataSearch?: string;
  caseId?: string;
  /** JSON-encoded MUI DataGrid sortModel (array). */
  sort?: string;
  /** JSON-encoded MUI DataGrid filterModel (object). */
  filters?: string;
}

export interface ListDocumentsResponse {
  documents: Document[];
  total_count: number;
  skip: number;
}

// OCR types
export interface OCRGeometry {
  BoundingBox: {
    Width: number;
    Height: number;
    Left: number;
    Top: number;
  };
  Polygon: Array<{ X: number; Y: number }>;
}

export interface OCRBlock {
  BlockType: 'PAGE' | 'LINE' | 'WORD';
  Confidence: number;
  Text?: string;
  Geometry: OCRGeometry;
  Id: string;
  Relationships?: Array<{
    Type: string;
    Ids: string[];
  }>;
  Page: number;
}

export interface GetOCRBlocksParams {
  documentId: string;
}

export interface GetOCRTextParams {
  documentId: string;
  pageNum?: number;
}

export interface GetOCRMetadataParams {
  documentId: string;
}

export interface GetOCRMetadataResponse {
  n_pages: number;
  ocr_date: string;
  ocr_type: string | null;
}

// LLM types
export interface LLMMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface LLMChatRequest {
  model: string;
  messages: LLMMessage[];
  max_tokens?: number;
  temperature?: number;
  stream?: boolean;
}

export interface LLMChatChoice {
  index: number;
  message: {
    role: "assistant";
    content: string;
  };
  finish_reason: string;
}

export interface LLMChatUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface LLMChatResponse {
  id: string;
  object: "chat.completion";
  created: number;
  model: string;
  choices: LLMChatChoice[];
  usage: LLMChatUsage;
}

export interface LLMChatStreamChunk {
  chunk: string;
  done: boolean;
}

export interface LLMChatStreamError {
  error: string;
}

/** A chat turn: the whole conversation so far, ending with the user's question (chat is stateless). */
export interface KbChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface KbChatRequest {
  messages: KbChatMessage[];
  /** This model, else the knowledge base's, the team's chat model, or the first enabled chat model. */
  model?: string | null;
  temperature?: number | null;
  max_tokens?: number | null;
  stream?: boolean;
  scope?: KbScope | null;
  /** The chat route of a scope only: a knowledge base whose scope is ANDed with ``scope``. */
  knowledge_base_id?: string | null;
}

/** A passage a model was given, numbered for citation. */
export interface KbChatSource {
  n: number;
  document_id: string;
  source: string;
  page_start: number;
  page_end: number;
  heading_path: string | null;
  content: string;
  case_id: string | null;
}

/** One event of a streamed answer. */
export interface KbChatEvent {
  chunk?: string;
  type?: 'tool_call' | 'tool_result';
  tool_name?: string;
  arguments?: { query: string; top_k: number };
  iteration?: number;
  passages?: number;
  sources?: number[] | KbChatSource[];
  model?: string;
  coverage?: KbCoverage;
  usage?: { prompt_tokens: number; completion_tokens: number };
  error?: string;
  done: boolean;
}

/** A non-streamed answer. */
export interface KbChatResponse {
  text: string;
  sources: KbChatSource[];
  coverage: KbCoverage;
  tool_calls: KbChatEvent[];
  tool_results: KbChatEvent[];
  usage: { prompt_tokens: number; completion_tokens: number };
  model: string;
}

/** KB / document chat thread list item (same shape as document agent threads). */
export interface ChatThreadSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ChatThreadDetail {
  id: string;
  title: string;
  messages: Array<Record<string, unknown>>;
  extraction: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface CreateChatThreadResponse {
  thread_id: string;
}

export interface KBChatStreamChunk {
  chunk?: string;
  type?: 'tool_call' | 'tool_result';
  tool_name?: string;
  arguments?: any;
  results_count?: number;
  iteration?: number;
  error?: string;
  done: boolean;
}

export interface KBChatStreamError {
  error: string;
  done: boolean;
}

export interface LLMEmbeddingTestRequest {
  model: string;
  input: string;
}

export interface LLMEmbeddingTestResponse {
  model: string;
  dimensions: number;
  embedding: number[];
  usage?: {
    prompt_tokens?: number;
    total_tokens?: number;
  } | null;
}

export interface LLMEmbeddingTestRequest {
  model: string;
  input: string;
}

export interface LLMEmbeddingTestResponse {
  model: string;
  dimensions: number;
  embedding: number[];
  usage?: {
    prompt_tokens?: number;
    total_tokens?: number;
  } | null;
}

export interface ListLLMModelsParams {
  providerName?: string;
  providerEnabled?: boolean;
  llmEnabled?: boolean;
  /** Use chat-agent model list (fallback: all enabled) */
  chatAgentOnly?: boolean;
  /** OCR-capable subset (litellm_models_ocr); use for LLM OCR team settings */
  ocrOnly?: boolean;
}

export interface LLMChatModel {
  litellm_model: string;
  litellm_provider: string;
  max_input_tokens: number;
  max_output_tokens: number;
  input_cost_per_token: number;
  output_cost_per_token: number;
  /** Mongo llm_providers.name */
  provider_name?: string;
  provider_display_name?: string;
}

export interface LLMEmbeddingModel {
  litellm_model: string;
  litellm_provider: string;
  max_input_tokens: number;
  dimensions: number;
  input_cost_per_token: number;
  input_cost_per_token_batches: number;
}

export interface ListLLMModelsResponse {
  chat_models: LLMChatModel[];
  embedding_models: LLMEmbeddingModel[];
}

export interface ListTeamLLMModelsResponse {
  models: string[];
  /** Model used instead of a prompt's model that is not enabled, and for prompts without a model. */
  default_model?: string | null;
}

export interface ListTeamLLMModelsParams {
  /** Chat-agent subset (litellm_models_chat_agent, fallback enabled), filtered to chat mode. */
  chatOnly?: boolean;
  /** All enabled models except embedding models (flow LLM pickers). */
  excludeEmbeddings?: boolean;
}

export interface LLMProvider {
  name: string;
  display_name: string;
  litellm_provider: string;
  litellm_models_enabled: string[];
  litellm_models_available: string[];
  litellm_models_chat_agent: string[];
  enabled: boolean;
  token: string | null;
  token_created_at: string | null;
}

export interface ListLLMProvidersResponse {
  providers: LLMProvider[];
}

export interface SetLLMProviderConfigRequest {
  litellm_models_enabled: string[] | null;
  litellm_models_chat_agent: string[] | null;
  enabled: boolean | null;
  token: string | null;
}

export interface RunLLMParams {
  documentId: string;
  promptRevId: string;
  force?: boolean;
}

export interface RunLLMResponse {
  result_id: string;
  status: string;
}

export interface GetLLMResultParams {
  documentId: string;
  /**
   * Stable prompt ID. When provided, returns the latest available result for this
   * prompt regardless of version (promptRevId/promptRevIdFallback are ignored).
   */
  promptId?: string;
  promptRevId?: string;
  promptRevIdFallback?: boolean;
  /** @deprecated Use promptRevIdFallback instead. Retained for backward compatibility. */
  fallback?: boolean;
}

export interface GetLLMResultResponse {
  prompt_revid: string;
  prompt_id: string;
  prompt_version: number;
  document_id: string;
  llm_result: Record<string, JsonValue>;
  updated_llm_result: Record<string, JsonValue>;
  is_edited: boolean;
  is_verified: boolean;
  created_at: string;
  updated_at: string;
  /** Sanitized prompt and optional grouped-peer match metadata for this run. */
  run?: {
    prompt?: string;
    match_values?: Record<string, unknown>;
    match_document_ids?: string[];
    /** Document IDs included in a case-scoped LLM run. */
    document_ids?: string[];
  };
}

export interface DeleteLLMResultParams {
  documentId: string;
  promptId: string;
}

export type BulkAnalyzeLLMMode = 'all' | 'missing' | 'outdated';

export interface BulkAnalyzeDocumentFilters {
  name_search?: string;
  tag_ids?: string[];
  metadata_search?: Record<string, string>;
  filters?: Record<string, unknown>;
}

export interface BulkAnalyzeLLMParams {
  tagId: string;
  mode: BulkAnalyzeLLMMode;
  documentFilters?: BulkAnalyzeDocumentFilters;
}

export interface BulkAnalyzeExecutionItem {
  document_id: string;
  document_name: string;
}

export interface BulkAnalyzePromptGroup {
  prompt_revid: string;
  prompt_id: string;
  prompt_version: number;
  name: string;
  executions: BulkAnalyzeExecutionItem[];
}

export interface BulkAnalyzeLLMResponse {
  total_executions: number;
  groups: BulkAnalyzePromptGroup[];
}

export type BulkAnalyzeOCRMode = BulkAnalyzeLLMMode;

export interface BulkAnalyzeOCRParams {
  tagId?: string;
  mode: BulkAnalyzeOCRMode;
  documentFilters?: BulkAnalyzeDocumentFilters;
}

export interface BulkAnalyzeOCRExecutionItem {
  document_id: string;
  document_name: string;
  reason?: string;
}

export interface BulkAnalyzeOCRResponse {
  total_executions: number;
  executions: BulkAnalyzeOCRExecutionItem[];
}

export type BulkAnalyzeFlowsMode = BulkAnalyzeLLMMode;

export interface BulkAnalyzeFlowsParams {
  tagId?: string;
  flowIds?: string[];
  mode: BulkAnalyzeFlowsMode;
  documentFilters?: BulkAnalyzeDocumentFilters;
}

export interface BulkAnalyzeFlowsExecutionItem {
  document_id: string;
  document_name: string;
  reason?: 'missing' | 'outdated' | 'forced';
}

export interface BulkAnalyzeFlowsGroup {
  flow_id: string;
  flow_name: string;
  flow_version: number;
  trigger_type: 'docrouter.trigger';
  event_type?: string;
  executions: BulkAnalyzeFlowsExecutionItem[];
}

export interface BulkAnalyzeFlowsResponse {
  total_executions: number;
  groups: BulkAnalyzeFlowsGroup[];
}

// User types
export interface User {
  id: string;
  email: string;
  name: string | null;
  is_sysadmin: boolean;
  email_verified: boolean | null;
  created_at: string;
  updated_at: string;
  has_password: boolean;
  has_seen_tour: boolean;
}

export interface UserCreate {
  email: string;
  name: string;
  password: string;
}

export interface UserUpdate {
  name?: string;
  email?: string;
  password?: string;
  /** Required when changing your own password, if the account already has one. */
  current_password?: string;
  is_sysadmin?: boolean;
  email_verified?: boolean;
  has_seen_tour?: boolean;
}


export interface ListUsersParams {
  skip?: number;
  limit?: number;
  team_id?: string;
  user_id?: string;
  search_name?: string;
}

export interface ListUsersResponse {
  users: User[];
  total_count: number;
  skip: number;
}

// Tag types
export interface Case {
  case_id: string;
  name: string;
  tag_ids: string[];
  metadata: Record<string, string>;
  document_count: number;
  created_by: string;
  created_at: string;
  updated_at: string;
}

export interface ListCasesParams {
  skip?: number;
  limit?: number;
  caseIdSearch?: string;
  tagIds?: string;
  metadataSearch?: string;
  updatedAfter?: string;
  updatedBefore?: string;
  /** JSON-encoded MUI DataGrid sortModel (array). */
  sort?: string;
  /** JSON-encoded MUI DataGrid filterModel (object). */
  filters?: string;
}

export interface ListCasesResponse {
  cases: Case[];
  total_count: number;
  skip: number;
}

export interface CreateCaseParams {
  name: string;
  tag_ids?: string[];
  metadata?: Record<string, string>;
}

export interface UpdateCaseParams {
  name?: string;
  tag_ids?: string[];
  metadata?: Record<string, string>;
}

export interface CaseLlmRunStartResponse {
  message: string;
  queue_message_id: string;
}

export interface CaseLlmRunSummary {
  run_id: string;
  prompt_revid: string;
  prompt_version: number;
  document_ids: string[];
  llm_result: Record<string, unknown> | null;
  created_at: string;
  status: string;
  run?: {
    prompt?: string;
    document_ids?: string[];
    match_values?: Record<string, unknown>;
    match_document_ids?: string[];
  };
}

export interface CaseLlmResultsResponse {
  prompt_id: string;
  latest_prompt_revid: string;
  stale: boolean;
  stale_reasons: string[];
  current_document_ids: string[];
  case_run: CaseLlmRunSummary | null;
}

export interface Tag {
  id: string;
  name: string;
  color: string;
  description?: string;
  created_at: string;
  updated_at: string;
}

export interface CreateTagParams {
  tag: Omit<Tag, 'id' | 'created_at' | 'updated_at'>;
}

export interface ListTagsParams {
  skip?: number;
  limit?: number;
  nameSearch?: string;
  /** JSON-encoded MUI DataGrid sortModel (array). */
  sort?: string;
  /** JSON-encoded MUI DataGrid filterModel (object). */
  filters?: string;
}

export interface ListTagsResponse {
  tags: Tag[];
  total_count: number;
  skip: number;
}

export interface UpdateTagParams {
  tagId: string;
  tag: Partial<Omit<Tag, 'id' | 'created_at' | 'updated_at'>>;
}

export interface DeleteTagParams {
  tagId: string;
}

// Payment types
export interface PortalSessionResponse {
  url: string;
}




export interface CreditConfig {
  price_per_credit: number;
  currency: string;
  min_cost: number;
  max_cost: number;
}

export interface CreditUpdateResponse {
  credits_added: number;
  new_balance: number;
}

export interface UsageRangeRequest {
  start_date: string;
  end_date: string;
}

export interface UsageRangeResponse {
  usage: Array<{
    date: string;
    credits_used: number;
  }>;
}

// Form types
export interface FormResponseFormat {
  json_formio?: object | null;
  json_formio_mapping?: Record<string, FieldMapping>;
}

export interface FieldMappingSource {
  promptRevId: string;
  promptName: string;
  schemaFieldPath: string;
  schemaFieldName: string;
  schemaFieldType: string;
}

export interface FieldMapping {
  sources: FieldMappingSource[];
  mappingType: 'direct' | 'concatenated' | 'calculated' | 'conditional';
  concatenationSeparator?: string;
}

export interface Form {
  form_revid: string;
  form_id: string;
  form_version: number;
  name: string;
  response_format: FormResponseFormat;
  created_at: string;
  created_by: string;
  tag_ids?: string[];
}

export interface CreateFormParams {
  teamId: string;
  name: string;
  response_format: FormResponseFormat;
}

export interface ListFormsParams {
  teamId: string;
  skip?: number;
  limit?: number;
  tag_ids?: string;
  name_search?: string;
  /** JSON-encoded MUI DataGrid sortModel (array). */
  sort?: string;
  /** JSON-encoded MUI DataGrid filterModel (object). */
  filters?: string;
}

export interface ListFormsResponse {
  forms: Form[];
  total_count: number;
  skip: number;
}

export interface GetFormParams {
  teamId: string;
  formRevId: string;
}

export interface UpdateFormParams {
  teamId: string;
  formId: string;
  form: Partial<Omit<Form, 'form_revid' | 'form_id' | 'form_version' | 'created_at' | 'created_by'>>;
}

export interface DeleteFormParams {
  teamId: string;
  formId: string;
}

export interface FormSubmission {
  id: string;
  team_id: string;
  form_revid: string;
  submission_data: Record<string, unknown>;
  submitted_by?: string;
  created_at: string;
  updated_at: string;
}

export interface SubmitFormParams {
  teamId: string;
  documentId: string;
  formRevId: string;
  submission_data: Record<string, unknown>;
  submitted_by?: string;
}

export interface GetFormSubmissionParams {
  teamId: string;
  documentId: string;
  formRevId: string;
}

export interface DeleteFormSubmissionParams {
  teamId: string;
  documentId: string;
  formRevId: string;
}

// Prompt types
export interface Prompt {
  prompt_revid: string;
  prompt_id: string;
  prompt_version: number;
  name: string;
  content: string;
  schema_id?: string;
  schema_version?: number;
  tag_ids?: string[];
  model?: string;
  /** What the model may search while it reads a document (a knowledge base). */
  knowledge?: PromptKnowledge | null;
  include?: {
    ocr_text?: boolean;
    metadata_keys?: string[];
    pdf?: boolean;
  };
  created_at: string;
  created_by: string;
}

export interface CreatePromptParams {
  teamId: string;
  prompt: Omit<Prompt, 'prompt_revid' | 'prompt_id' | 'prompt_version' | 'created_at' | 'created_by'>;
}

export interface ListPromptsParams {
  teamId: string;
  skip?: number;
  limit?: number;
  document_id?: string;
  tag_ids?: string;
  nameSearch?: string;
  /** JSON-encoded MUI DataGrid sortModel (array). */
  sort?: string;
  /** JSON-encoded MUI DataGrid filterModel (object). */
  filters?: string;
}

export interface ListPromptsResponse {
  prompts: Prompt[];
  total_count: number;
  skip: number;
}

export interface GetPromptParams {
  teamId: string;
  promptRevId: string;
}

export interface UpdatePromptParams {
  teamId: string;
  promptId: string;
  prompt: Partial<Omit<Prompt, 'prompt_revid' | 'prompt_id' | 'prompt_version' | 'created_at' | 'created_by'>>;
}

export interface DeletePromptParams {
  teamId: string;
  promptId: string;
}


// Schema types
export interface SchemaProperty {
  type: 'string' | 'integer' | 'number' | 'boolean' | 'array' | 'object';
  description?: string;
  items?: SchemaProperty;  // For array types
  properties?: Record<string, SchemaProperty>;  // For object types
  additionalProperties?: boolean;  // Add this for object types
  required?: string[];  // Add this for object types to specify required properties
}

export interface SchemaResponseFormat {
  type: 'json_schema';
  json_schema: {
    name: string;
    schema: {
      type: 'object';
      properties: Record<string, SchemaProperty>;
      required: string[];
      additionalProperties: boolean;
    };
    strict: boolean;
  };
}

export interface Schema {
  schema_revid: string;
  schema_id: string;
  schema_version: number;
  name: string;
  response_format: SchemaResponseFormat;
  created_at: string;
  created_by: string;
}

export interface SchemaConfig {
  name: string;
  response_format: SchemaResponseFormat;
}

export interface CreateSchemaParams {
  teamId: string;
  name: string;
  response_format: SchemaResponseFormat;
}

export interface ListSchemasParams {
  teamId: string;
  skip?: number;
  limit?: number;
  nameSearch?: string;
  /** JSON-encoded MUI DataGrid sortModel (array). */
  sort?: string;
  /** JSON-encoded MUI DataGrid filterModel (object). */
  filters?: string;
}

export interface ListSchemasResponse {
  schemas: Schema[];
  total_count: number;
  skip: number;
}

export interface GetSchemaParams {
  teamId: string;
  schemaRevId: string;
}

export interface UpdateSchemaParams {
  teamId: string;
  schemaId: string;
  schema: Partial<Omit<Schema, 'schema_revid' | 'schema_id' | 'schema_version' | 'created_at' | 'created_by'>>;
}

export interface DeleteSchemaParams {
  teamId: string;
  schemaId: string;
}

// Invitation types
export interface InvitationResponse {
  id: string;
  email: string;
  team_id: string;
  team_name?: string;
  role: string;
  user_exists?: boolean;
  created_at: string;
  expires_at: string;
  /** In the creator's response only: the link to share (always set when created). */
  invitation_url?: string | null;
  /** In the creator's response only: false when email is not configured and no email was sent. */
  email_sent?: boolean | null;
}

/** GET /v0/account/auth/capabilities (public). */
export interface AuthCapabilities {
  email_enabled: boolean;
  registration_enabled: boolean;
  google: boolean;
  github: boolean;
  /** DEPLOYMENT_MODE: "default" or "aws-marketplace" (enterprise-only teams, no credits or plans). */
  deployment_mode?: string;
  /** AWS Marketplace: the bootstrap admin still has its initial password (the EC2 instance ID). */
  initial_admin_sign_in?: boolean;
}

/** POST /v0/account/auth/email-change and /confirm. */
export interface EmailChangeResponse {
  /** "changed": applied now (no email configured, or confirmed); "pending": confirmation link sent. */
  status: 'changed' | 'pending';
  /** The account's email after the call (unchanged while pending). */
  email: string;
  pending_email?: string | null;
}

export type EmailTransport = 'ses' | 'smtp' | 'none';
export type SmtpSecurity = 'starttls' | 'ssl' | 'none';

export interface SmtpSettings {
  host: string;
  port: number;
  username: string;
  from_email: string;
  security: SmtpSecurity;
  has_password: boolean;
}

/** GET /v0/account/email/settings (sysadmin). */
export interface EmailSettings {
  transport: EmailTransport;
  forced_transport?: EmailTransport | null;
  ses_from_email?: string | null;
  smtp?: SmtpSettings | null;
}

export interface SmtpSettingsUpdate {
  host: string;
  port?: number;
  username?: string;
  /** Omit or null to keep the stored password; empty string clears it. */
  password?: string | null;
  from_email?: string;
  security?: SmtpSecurity;
}

export interface CreateInvitationRequest {
  email: string;
  team_id?: string;
}

export interface ListInvitationsParams {
  skip?: number;
  limit?: number;
}

export interface ListInvitationsResponse {
  invitations: InvitationResponse[];
  total_count: number;
  skip: number;
}

export interface AcceptInvitationRequest {
  name: string;
  password: string;
}

// Payment types
export interface PortalSessionResponse {
  payment_portal_url: string;
  stripe_enabled: boolean;
}

export interface SubscriptionPlan {
  plan_id: string;
  name: string;
  base_price: number;
  included_spus: number;
  features: string[];
  currency: string;
  interval: string;
}

export interface SubscriptionResponse {
  plans: SubscriptionPlan[];
  current_plan: string | null;
  subscription_status: string | null;
  cancel_at_period_end: boolean;
  current_period_start: number | null;
  current_period_end: number | null;
  stripe_enabled: boolean;
  stripe_payments_portal_enabled: boolean;
}


export interface UsageData {
  subscription_type: string | null;
  usage_unit: string;
  period_metered_usage: number;
  total_metered_usage: number;
  remaining_included: number;
  purchased_credits: number;
  purchased_credits_used: number;
  purchased_credits_remaining: number;
  granted_credits: number;
  granted_credits_used: number;
  granted_credits_remaining: number;
  period_start: number | null;
  period_end: number | null;
}

export interface UsageResponse {
  usage_source: string;
  data: UsageData;
}

export interface UsageRangeRequest {
  start_date: string;
  end_date: string;
}

export interface UsageDataPoint {
  date: string;
  spus: number;
  operation: string;
  source: string;
}

export interface UsageRangeResponse {
  data_points: UsageDataPoint[];
  total_spus: number;
}

// AWS Config types (GET: full access_key_id, secret_access_key redacted; POST: full keys)
export interface AWSConfig {
  /** Empty when the instance's IAM role is used (no stored keys). */
  access_key_id: string;
  secret_access_key: string;
  /** GET only: the install's bucket, AWS_S3_BUCKET_NAME (not editable; ignored when sent). */
  s3_bucket_name?: string;
  created_at: string;
  /** "access_keys": stored IAM user keys; "instance_role": the default chain (EC2 instance role). */
  credentials?: 'access_keys' | 'instance_role';
  /** SES, and the default for bedrock_region. Empty: AWS_REGION (the AMI's region), else us-east-1. */
  region?: string;
  /** Bedrock calls. Empty: region. */
  bedrock_region?: string;
  /** Bedrock inference profiles: "global" (default) or "geo". Empty: global. */
  bedrock_scope?: '' | 'global' | 'geo';
  /** GET only: the region each service uses (S3 and Textract: the bucket's region once known). */
  effective_regions?: AWSEffectiveRegions;
  /** GET only: the last "Check AWS setup" result; null if never run. */
  setup_check?: AWSSetupCheck | null;
}

export interface AWSSetupCheckItem {
  name: string;
  /** The service row the check belongs to. */
  service?: 'credentials' | 's3' | 'textract' | 'ses' | 'bedrock';
  status: 'ok' | 'warning' | 'failed' | 'skipped';
  detail: string;
  /** What to do when the check failed (empty when OK). */
  fix: string;
}

export interface AWSSetupCheck {
  checked_at: string;
  ok: boolean;
  regions: AWSEffectiveRegions;
  checks: AWSSetupCheckItem[];
}

export interface AWSEffectiveRegions {
  region: string;
  s3: string;
  textract: string;
  ses: string;
  bedrock: string;
  bedrock_scope: 'global' | 'geo';
  /** Null until the bucket's region was looked up (first OCR run). */
  bucket_region: string | null;
}

/**
 * POST: full service account JSON.
 * GET: masked JSON prefix (same rules as LLM token display); other fields are non-secret metadata from the key.
 */
export interface GCPConfig {
  service_account_json: string;
  project_id?: string;
  private_key_id?: string;
  client_email?: string;
  client_id?: string;
}

/** GET: ``client_secret`` masked; ``tenant_id``, ``client_id``, ``api_base`` returned in full. POST: all fields required in full. */
export interface AzureServicePrincipalConfig {
  tenant_id: string;
  client_id: string;
  client_secret: string;
  /** Foundry / Azure AI base URL (LiteLLM ``api_base``). Stored plaintext in DB. */
  api_base: string;
}

/** GET/PATCH: deployment-wide worker limits (admin only). */
export interface SystemSettings {
  textract_max_concurrent: number;
  llm_max_concurrent_by_model: Record<string, number>;
  /** "Default model" setting; null: the first enabled chat model is used. */
  default_llm_model?: string | null;
  /** The model used as default now (the setting, or the first enabled chat model); null if none. */
  effective_default_llm_model?: string | null;
  /** Enabled chat models that support structured output (valid values for default_llm_model). */
  default_llm_model_choices?: string[];
  n_ocr_workers: number;
  n_llm_workers: number;
  n_kb_index_workers: number;
  n_webhook_workers: number;
  n_flow_run_workers: number;
  updated_at?: string | null;
}

export interface SystemSettingsUpdate {
  textract_max_concurrent?: number;
  llm_max_concurrent_by_model?: Record<string, number>;
  /** An enabled chat model with structured output; null clears the setting. */
  default_llm_model?: string | null;
  n_ocr_workers?: number;
  n_llm_workers?: number;
  n_kb_index_workers?: number;
  n_webhook_workers?: number;
  n_flow_run_workers?: number;
}

/** Safe license status (any authenticated user). */
export interface LicenseStatus {
  valid: boolean;
  mode: 'licensed' | 'grace' | 'expired' | 'unlicensed' | 'invalid' | string;
  license_id?: string | null;
  customer_name?: string | null;
  issued_at?: string | null;
  not_before?: string | null;
  expires_at?: string | null;
  grace_days?: number | null;
  days_remaining?: number | null;
  in_grace: boolean;
  features: string[];
  limits: Record<string, number | null | undefined>;
  installation_id?: string | null;
  state: 'ok' | 'disabled' | string;
  checked_at?: string | null;
  code?: string | null;
  message?: string | null;
}

/** Admin license view including masked key preview. */
export interface LicenseAdminView extends LicenseStatus {
  masked_key?: string | null;
}

// Knowledge base types (one index per team, searched by scope; as doc-router-delta)

/** A range on a metadata value: numbers compare as numbers, text as text. */
export interface KbRange {
  gte?: string | number;
  gt?: string | number;
  lte?: string | number;
  lt?: string | number;
}

export interface KbScopeFilter {
  metadata?: Record<string, string | KbRange>;
  case_metadata?: Record<string, string | KbRange>;
  upload_date_from?: string | null;
  upload_date_to?: string | null;
}

/** Which documents a search covers. Every part is optional, at least one is given; parts are ANDed. */
export interface KbScope {
  tag_ids?: string[];
  tag_match?: 'any' | 'all';
  case_ids?: string[];
  doc_ids?: string[];
  filter?: KbScopeFilter;
}

/** A knowledge base: a saved scope. Nothing is copied from the documents. */
export interface KnowledgeBase {
  kb_id: string;
  id: string;
  name: string;
  description: string;
  system_prompt: string | null;
  scope: KbScope;
  tag_ids: string[];
  /** The chat model it prefers. */
  model: string | null;
  /** The scope's documents and pages now. */
  document_count: number;
  page_count: number;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeBaseConfig {
  name: string;
  description?: string;
  system_prompt?: string | null;
  scope?: KbScope | null;
  /** A shorthand for ``scope.tag_ids``. */
  tag_ids?: string[];
  model?: string | null;
}

export interface KnowledgeBaseUpdate {
  name?: string;
  description?: string;
  system_prompt?: string | null;
  scope?: KbScope | null;
  /** Replaces the scope's tags. */
  tag_ids?: string[] | null;
  model?: string | null;
}

export interface ListKnowledgeBasesParams {
  teamId?: string;
  skip?: number;
  limit?: number;
  name_search?: string;
}

export interface ListKnowledgeBasesResponse {
  knowledge_bases: KnowledgeBase[];
  total_count: number;
}

export interface GetKnowledgeBaseParams {
  teamId?: string;
  kbId: string;
}

export interface CreateKnowledgeBaseParams {
  teamId?: string;
  kb: KnowledgeBaseConfig;
}

export interface UpdateKnowledgeBaseParams {
  teamId?: string;
  kbId: string;
  update: KnowledgeBaseUpdate;
}

export interface DeleteKnowledgeBaseParams {
  teamId?: string;
  kbId: string;
}

type KbCountsByState = {
  total: number;
  indexed: number;
  indexing: number;
  skipped: number;
  failed: number;
  not_indexed: number;
  not_ready: number;
};

/** How much of a scope is searchable, and the OCR a preparation would run. */
export interface KbCoverage {
  documents: KbCountsByState;
  pages: KbCountsByState;
  ocr: { documents: number; pages: number; uncounted_documents: number };
  page_limit: number;
  auto_ocr_pages: number;
}

export interface KbPrepareResponse {
  status: 'queued' | 'ready' | 'confirmation_required';
  queued: number;
  coverage: KbCoverage;
}

export interface KbSearchRequest {
  query: string;
  scope?: KbScope | null;
  top_k?: number;
  skip?: number;
  coalesce_neighbors?: number | null;
  /** A saved scope to search, ANDed with ``scope``. */
  knowledge_base_id?: string | null;
}

export interface KbSearchResult {
  content: string;
  /** The document's name. */
  source: string;
  document_id: string;
  /** Null for a neighbouring passage. */
  relevance: number | null;
  chunk_index: number;
  is_matched: boolean;
  page_start: number;
  page_end: number;
  heading_path: string | null;
  chunk_type: string;
  case_id: string | null;
  /** A match's place in the results, 1 the best; null for a neighbouring passage. */
  rank: number | null;
  /** A neighbouring passage's match (its rank); null for a match. */
  neighbor_of: number | null;
  /** The branches that found a match: "lexical" (its words), "semantic" (its meaning). */
  matched_by: Array<'lexical' | 'semantic'>;
}

export interface KbSearchResponse {
  results: KbSearchResult[];
  query: string;
  total_count: number;
  skip: number;
  top_k: number;
  coverage: KbCoverage;
}

/** A document's index: its status, and whether its passages are current. */
export interface KbDocumentIndex {
  document_id: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'skipped' | 'evicted' | null;
  status_detail: string | null;
  error: string | null;
  chunk_count: number | null;
  model: string | null;
  completed_at: string | null;
  current: boolean;
}

/** One passage of a document as the index holds it (GET .../knowledge/index/{id}/passages). */
export interface KbPassage {
  chunk_index: number;
  content: string;
  token_count: number;
  page_start: number;
  page_end: number;
  heading_path: string | null;
  chunk_type: string;
}

export interface KbPassagesResponse {
  document_id: string;
  passages: KbPassage[];
  total_count: number;
  skip: number;
  limit: number;
}

export type KbDocumentState = 'indexed' | 'indexing' | 'skipped' | 'failed' | 'not_indexed' | 'not_ready';

/** One document of a scope with its index state (a knowledge base's Documents tab). */
export interface KbScopeDocument {
  document_id: string;
  document_name: string;
  case_id: string | null;
  upload_date: string | null;
  page_count: number;
  state: KbDocumentState;
  status_detail: string | null;
  error: string | null;
  chunk_count: number | null;
  completed_at: string | null;
}

export interface KbScopeDocumentsParams {
  states?: KbDocumentState[];
  skip?: number;
  limit?: number;
}

export interface KbScopeDocumentsResponse {
  documents: KbScopeDocument[];
  total_count: number;
  /** Every state's count, before the ``states`` filter. */
  counts: Record<KbDocumentState, number>;
  skip: number;
  limit: number;
}

export interface KbKeptTag {
  tag_id: string;
  /** Pages; the team's ``kept_tag_page_limit`` when absent. */
  page_limit?: number | null;
}

export interface KbKeptTagSummary {
  tag_id: string;
  name: string | null;
  page_limit: number;
  documents: number;
  pages: number;
  pinned_documents: number;
  pinned_pages: number;
  indexed_documents: number;
  waiting_documents: number;
  waiting_pages: number;
  too_large_documents: number;
  not_ready_documents: number;
}

export interface KbKeptTags {
  tags: KbKeptTagSummary[];
  pinned_pages: number;
  total_page_limit: number;
  auto_ocr_pages: number;
}

export interface KbKeptTagPreview {
  page_limit: number;
  total_page_limit: number;
  documents: number;
  pages: number;
  pinned_documents: number;
  pinned_pages: number;
  waiting_documents: number;
  waiting_pages: number;
  too_large_documents: number;
  ocr_documents: number;
  ocr_pages: number;
  auto_ocr_pages: number;
  confirmation_required: boolean;
}

export type KbKeptTagsSaved =
  | ({ status: 'saved' } & KbKeptTags)
  | { status: 'confirmation_required'; ocr_pages: number; auto_ocr_pages: number; tags: KbKeptTagPreview[] };

export type KbChunkerType = 'recursive' | 'token' | 'word' | 'sentence';
export type KbChunkingPreset = 'standard' | 'short' | 'long' | 'custom';

/** The team's knowledge base settings (``kb_config`` of the team). */
export interface KbConfig {
  embedding_model: string;
  chunking: {
    preset: KbChunkingPreset;
    chunker_type: KbChunkerType;
    chunk_size: number;
    chunk_overlap: number;
    preprocess: {
      strip_page_numbers: boolean;
      strip_page_breaks: boolean;
      strip_patterns: string[];
      heading_split_depth: number;
      prepend_heading_path: boolean;
    };
  };
  kept_tag_page_limit: number;
  kept_total_page_limit: number;
  scope_page_limit: number;
  auto_ocr_pages: number;
  eviction_days: number;
  coalesce_neighbors: number;
  kept_tags: KbKeptTag[];
  chat_model: string | null;
}

/** What the knowledge base settings offer. */
export interface KbCatalog {
  embedding_models: Array<{
    id: string;
    name: string;
    provider: string;
    width: number;
    max_input_tokens: number;
    price_per_million_tokens: number;
    description: string;
  }>;
  default_embedding_model: string;
  chunker_types: KbChunkerType[];
  chunking_presets: Array<{ name: string; chunk_size: number; chunk_overlap: number }>;
  min_chunk_size: number;
  max_chunk_size: number;
}

/** What a prompt lets the model search while it reads a document: a knowledge base. */
export interface PromptKnowledge {
  knowledge_base_id: string | null;
  /** Only its documents in the document's case (the document alone when it has none). */
  same_case?: boolean;
  top_k?: number;
  max_rounds?: number | null;
}
