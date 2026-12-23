export interface TeamMember {
  user_id: string;
  permission_group_ids: string[];
}

export type TeamType = 'individual' | 'business' | 'enterprise';

/** Textract AnalyzeDocument feature types (used when `mode` is `textract`). */
export interface TeamOcrTextractSettings {
  feature_types: string[];
}

export type TeamOcrMistralSettings = Record<string, never>;

export type TeamOcrMistralVertexSettings = Record<string, never>;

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

export interface TeamOcrCatalog {
  textract_feature_types: string[];
  modes: string[];
  /** False when Mistral provider is off or no models enabled in llm_providers. */
  mistral_enabled?: boolean;
  /** False when GCP credentials are not configured in cloud_config. */
  mistral_vertex_enabled?: boolean;
  /** False without an S3 bucket (a local-disk install with no AWS_S3_BUCKET_NAME). */
  textract_enabled?: boolean;
}

export type FlowLogLevel = 'ERROR' | 'INFO' | 'TRACE';

export interface Team {
  id: string;
  name: string;
  type: TeamType;
  members: TeamMember[];
  /** When true, experimental flow credential kinds are shown and can be created. */
  experimental_features?: boolean;
  /** Flow execution trace verbosity stored on execution ``run_data[].trace``. */
  flow_log_level?: FlowLogLevel;
  ocr_config: TeamOcrConfig;
  ocr_catalog: TeamOcrCatalog;
  created_at: string;
  updated_at: string;
}

export interface CreateTeamRequest {
  name: string;
  type?: TeamType;
  experimental_features?: boolean;
  flow_log_level?: FlowLogLevel;
  ocr_config?: Record<string, unknown>;
}

export interface UpdateTeamRequest {
  name?: string;
  type?: TeamType;
  members?: TeamMember[];
  experimental_features?: boolean;
  flow_log_level?: FlowLogLevel;
  ocr_config?: Record<string, unknown>;
}

export interface ListTeamsResponse {
  teams: Team[];
  total_count: number;
  skip: number;
}