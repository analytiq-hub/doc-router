import { HttpClient } from './http-client';
import {
  DocRouterAccountConfig,
  AccessToken,
  ListOrganizationsResponse,
  Organization,
  CreateOrganizationRequest,
  UpdateOrganizationRequest,
  CreateTokenRequest,
  ListAccessTokensResponse,
  TokenOrganizationResponse,
  ListLLMModelsParams,
  ListLLMModelsResponse,
  LLMEmbeddingTestRequest,
  LLMEmbeddingTestResponse,
  ListLLMProvidersResponse,
  SetLLMProviderConfigRequest,
  LLMChatRequest,
  LLMChatResponse,
  LLMChatStreamChunk,
  LLMChatStreamError,
  ListUsersParams,
  ListUsersResponse,
  UserCreate,
  UserUpdate,
  User,
  AWSConfig,
  AWSSetupCheck,
  AzureServicePrincipalConfig,
  GCPConfig,
  SystemSettings,
  SystemSettingsUpdate,
  LicenseStatus,
  LicenseAdminView,
  // Invitation types
  InvitationResponse,
  CreateInvitationRequest,
  ListInvitationsParams,
  ListInvitationsResponse,
  AcceptInvitationRequest,
  AuthCapabilities,
  EmailChangeResponse,
  EmailSettings,
  SmtpSettingsUpdate,
  // Payment types
  PortalSessionResponse,
  SubscriptionResponse,
  UsageResponse,
  CreditConfig,
  CreditUpdateResponse,
  UsageRangeRequest,
  UsageRangeResponse,
} from './types';

/**
 * DocRouterAccount - For account-level operations with account tokens
 * Use this for server-to-server integrations that need full account access
 */
export class DocRouterAccount {
  private http: HttpClient;

  constructor(config: DocRouterAccountConfig) {
    this.http = new HttpClient({
      baseURL: config.baseURL,
      token: config.accountToken,
      timeout: config.timeout,
      retries: config.retries,
      onAuthError: config.onAuthError,
    });
  }

  /**
   * Update the account token
   */
  updateToken(token: string): void {
    this.http.updateToken(token);
  }

  // --------------- Organizations ---------------
  async listOrganizations(params?: { 
    userId?: string;
    organizationId?: string;
    nameSearch?: string;
    memberSearch?: string;
    skip?: number;
    limit?: number;
  }): Promise<ListOrganizationsResponse> {
    const queryParams = new URLSearchParams();
    if (params?.userId) queryParams.append('user_id', params.userId);
    if (params?.organizationId) queryParams.append('organization_id', params.organizationId);
    if (params?.nameSearch) queryParams.append('name_search', params.nameSearch);
    if (params?.memberSearch) queryParams.append('member_search', params.memberSearch);
    if (params?.skip !== undefined) queryParams.append('skip', String(params.skip));
    if (params?.limit !== undefined) queryParams.append('limit', String(params.limit));
    return this.http.get<ListOrganizationsResponse>(`/v0/account/organizations?${queryParams.toString()}`);
  }

  async getOrganization(organizationId: string): Promise<Organization> {
    const response = await this.listOrganizations({ organizationId });
    return response.organizations[0];
  }

  async createOrganization(organization: CreateOrganizationRequest): Promise<Organization> {
    return this.http.post<Organization>(`/v0/account/organizations`, organization);
  }

  async updateOrganization(organizationId: string, update: UpdateOrganizationRequest): Promise<Organization> {
    return this.http.put(`/v0/account/organizations/${organizationId}`, update);
  }

  async deleteOrganization(organizationId: string) {
    return this.http.delete(`/v0/account/organizations/${organizationId}`);
  }

  // --------------- Tokens ---------------
  async createAccountToken(request: CreateTokenRequest): Promise<AccessToken> {
    return this.http.post(`/v0/account/access_tokens`, request);
  }

  async getAccountTokens(): Promise<AccessToken[]> {
    const resp = await this.http.get<ListAccessTokensResponse | AccessToken[]>(`/v0/account/access_tokens`);
    // Normalize to array for SDK consumers/tests
    return Array.isArray(resp) ? resp : (resp as ListAccessTokensResponse).access_tokens;
  }

  async deleteAccountToken(tokenId: string): Promise<void> {
    return this.http.delete(`/v0/account/access_tokens/${tokenId}`);
  }

  async createOrganizationToken(request: CreateTokenRequest, organizationId: string): Promise<AccessToken> {
    return this.http.post(`/v0/orgs/${organizationId}/access_tokens`, request);
  }

  /** Your organization tokens; org admins may pass ``allMembers`` to list every member's. */
  async getOrganizationTokens(
    organizationId: string,
    options: { allMembers?: boolean } = {},
  ): Promise<AccessToken[]> {
    const query = options.allMembers ? '?all_members=true' : '';
    const resp = await this.http.get<ListAccessTokensResponse | AccessToken[]>(
      `/v0/orgs/${organizationId}/access_tokens${query}`,
    );
    // Normalize to array for SDK consumers/tests
    return Array.isArray(resp) ? resp : (resp as ListAccessTokensResponse).access_tokens;
  }

  async deleteOrganizationToken(tokenId: string, organizationId: string): Promise<void> {
    return this.http.delete(`/v0/orgs/${organizationId}/access_tokens/${tokenId}`);
  }

  /**
   * Get the organization ID associated with an API token
   * @param token The API token to resolve
   * @returns The organization ID for org-specific tokens, or null for account-level tokens
   */
  async getOrganizationFromToken(token: string): Promise<TokenOrganizationResponse> {
    return this.http.get<TokenOrganizationResponse>(`/v0/account/token/organization?token=${encodeURIComponent(token)}`);
  }

  // --------------- LLM (account-level) ---------------
  async listLLMModels(params: ListLLMModelsParams): Promise<ListLLMModelsResponse> {
    return this.http.get<ListLLMModelsResponse>('/v0/account/llm/models', {
      params: {
        provider_name: params.providerName,
        provider_enabled: params.providerEnabled,
        llm_enabled: params.llmEnabled,
        chat_agent_only: params.chatAgentOnly,
        ocr_only: params.ocrOnly,
      }
    });
  }

  async listLLMProviders(): Promise<ListLLMProvidersResponse> {
    return this.http.get<ListLLMProvidersResponse>('/v0/account/llm/providers');
  }

  async setLLMProviderConfig(providerName: string, request: SetLLMProviderConfigRequest) {
    return this.http.put<SetLLMProviderConfigRequest>(`/v0/account/llm/provider/${providerName}`, request);
  }

  // --------------- Users ---------------
  async listUsers(params?: ListUsersParams): Promise<ListUsersResponse> {
    const queryParams = new URLSearchParams();
    if (params?.skip) queryParams.append('skip', String(params.skip));
    if (params?.limit) queryParams.append('limit', String(params.limit));
    if (params?.organization_id) queryParams.append('organization_id', params.organization_id);
    if (params?.user_id) queryParams.append('user_id', params.user_id);
    if (params?.search_name) queryParams.append('search_name', params.search_name);
    return this.http.get<ListUsersResponse>(`/v0/account/users?${queryParams.toString()}`);
  }

  async getUser(userId: string): Promise<User> {
    const response = await this.listUsers({ user_id: userId });
    return response.users[0];
  }

  async createUser(user: UserCreate): Promise<User> {
    return this.http.post<User>('/v0/account/users', user);
  }

  async updateUser(userId: string, update: UserUpdate): Promise<User> {
    return this.http.put<User>(`/v0/account/users/${userId}`, update);
  }

  async deleteUser(userId: string): Promise<void> {
    await this.http.delete(`/v0/account/users/${userId}`);
  }

  // --------------- Email Verification ---------------
  async sendVerificationEmail(userId: string) {
    return this.http.post(`/v0/account/email/verification/send/${userId}`);
  }

  async sendRegistrationVerificationEmail(userId: string) {
    return this.http.post(`/v0/account/email/verification/register/${userId}`);
  }

  async verifyEmail(token: string) {
    return this.http.post(`/v0/account/email/verification/${token}`);
  }

  // --------------- AWS Config ---------------
  async createAWSConfig(config: Omit<AWSConfig, 'created_at'>): Promise<AWSConfig> {
    return this.http.post('/v0/account/aws_config', config);
  }

  async getAWSConfig(): Promise<AWSConfig> {
    return this.http.get('/v0/account/aws_config');
  }

  /** Check AWS setup: credentials, bucket, Textract, and SES when email is sent with SES. */
  async checkAWSConfig(): Promise<AWSSetupCheck> {
    return this.http.post('/v0/account/aws_config/check', {});
  }

  async deleteAWSConfig(): Promise<void> {
    return this.http.delete('/v0/account/aws_config');
  }

  // --------------- GCP (Vertex) ---------------
  async createGCPConfig(config: GCPConfig): Promise<{ message: string }> {
    return this.http.post('/v0/account/gcp_config', config);
  }

  async getGCPConfig(): Promise<GCPConfig> {
    return this.http.get('/v0/account/gcp_config');
  }

  async deleteGCPConfig(): Promise<void> {
    return this.http.delete('/v0/account/gcp_config');
  }

  // --------------- Azure (Entra service principal) ---------------
  async createAzureConfig(
    config: AzureServicePrincipalConfig
  ): Promise<{ message: string }> {
    return this.http.post('/v0/account/azure_config', config);
  }

  async getAzureConfig(): Promise<AzureServicePrincipalConfig> {
    return this.http.get('/v0/account/azure_config');
  }

  async deleteAzureConfig(): Promise<void> {
    return this.http.delete('/v0/account/azure_config');
  }

  // --------------- System settings ---------------
  async getSystemSettings(): Promise<SystemSettings> {
    return this.http.get<SystemSettings>('/v0/account/system_settings');
  }

  async updateSystemSettings(update: SystemSettingsUpdate): Promise<SystemSettings> {
    return this.http.patch<SystemSettings>('/v0/account/system_settings', update);
  }

  // --------------- Product license ---------------
  async getLicenseStatus(): Promise<LicenseStatus> {
    return this.http.get<LicenseStatus>('/v0/account/license/status');
  }

  async getLicense(): Promise<LicenseAdminView> {
    return this.http.get<LicenseAdminView>('/v0/account/license');
  }

  async updateLicense(licenseKey: string): Promise<LicenseAdminView> {
    return this.http.put<LicenseAdminView>('/v0/account/license', {
      license_key: licenseKey,
    });
  }

  // --------------- Invitations ---------------
  async createInvitation(invitation: CreateInvitationRequest): Promise<InvitationResponse> {
    return this.http.post<InvitationResponse>('/v0/account/email/invitations', invitation);
  }

  async getInvitations(params?: ListInvitationsParams): Promise<ListInvitationsResponse> {
    const queryParams = new URLSearchParams();
    if (params?.skip !== undefined) queryParams.append('skip', String(params.skip));
    if (params?.limit !== undefined) queryParams.append('limit', String(params.limit));
    return this.http.get<ListInvitationsResponse>(`/v0/account/email/invitations?${queryParams.toString()}`);
  }

  async getInvitation(token: string): Promise<InvitationResponse> {
    return this.http.get<InvitationResponse>(`/v0/account/email/invitations/${token}`);
  }

  async acceptInvitation(token: string, data: AcceptInvitationRequest): Promise<{ message: string }> {
    return this.http.post<{ message: string }>(`/v0/account/email/invitations/${token}/accept`, data);
  }

  // --------------- Email settings ---------------
  /** Public: which email-based flows and OAuth providers are available. */
  async getAuthCapabilities(): Promise<AuthCapabilities> {
    return this.http.get<AuthCapabilities>('/v0/account/auth/capabilities');
  }

  /** Sysadmin: email transport in use and SMTP settings (password never returned). */
  async getEmailSettings(): Promise<EmailSettings> {
    return this.http.get<EmailSettings>('/v0/account/email/settings');
  }

  async updateSmtpSettings(settings: SmtpSettingsUpdate): Promise<EmailSettings> {
    return this.http.put<EmailSettings>('/v0/account/email/smtp', settings);
  }

  async deleteSmtpSettings(): Promise<EmailSettings> {
    return this.http.delete<EmailSettings>('/v0/account/email/smtp');
  }

  /** Change your own email. With email configured it waits for the link sent to the new address. */
  async requestEmailChange(newEmail: string, currentPassword?: string): Promise<EmailChangeResponse> {
    return this.http.post<EmailChangeResponse>('/v0/account/auth/email-change', {
      new_email: newEmail,
      ...(currentPassword ? { current_password: currentPassword } : {}),
    });
  }

  /** Apply a pending email change with the token from the confirmation email (public). */
  async confirmEmailChange(token: string): Promise<EmailChangeResponse> {
    return this.http.post<EmailChangeResponse>('/v0/account/auth/email-change/confirm', { token });
  }

  async sendTestEmail(toEmail: string): Promise<{ message: string; transport: string }> {
    return this.http.post<{ message: string; transport: string }>('/v0/account/email/test', { to_email: toEmail });
  }

  // --------------- Payments & Subscriptions ---------------
  async getCustomerPortal(orgId: string): Promise<PortalSessionResponse> {
    return this.http.post<PortalSessionResponse>(`/v0/orgs/${orgId}/payments/customer-portal`);
  }

  async getSubscription(orgId: string): Promise<SubscriptionResponse> {
    return this.http.get<SubscriptionResponse>(`/v0/orgs/${orgId}/payments/subscription`);
  }

  async activateSubscription(orgId: string): Promise<{ status: string; message: string }> {
    return this.http.put<{ status: string; message: string }>(`/v0/orgs/${orgId}/payments/subscription`);
  }

  async cancelSubscription(orgId: string): Promise<{ status: string; message: string }> {
    return this.http.delete<{ status: string; message: string }>(`/v0/orgs/${orgId}/payments/subscription`);
  }

  async getCurrentUsage(orgId: string): Promise<UsageResponse> {
    return this.http.get<UsageResponse>(`/v0/orgs/${orgId}/payments/usage`);
  }

  async addCredits(orgId: string, amount: number): Promise<CreditUpdateResponse> {
    return this.http.post<CreditUpdateResponse>(`/v0/orgs/${orgId}/payments/credits/add`, { amount });
  }

  async getCreditConfig(orgId: string): Promise<CreditConfig> {
    return this.http.get<CreditConfig>(`/v0/orgs/${orgId}/payments/credits/config`);
  }

  async purchaseCredits(orgId: string, request: { credits: number; success_url: string; cancel_url: string }): Promise<{ checkout_url: string; session_id: string }> {
    return this.http.post<{ checkout_url: string; session_id: string }>(`/v0/orgs/${orgId}/payments/credits/purchase`, request);
  }

  async getUsageRange(orgId: string, request: UsageRangeRequest): Promise<UsageRangeResponse> {
    const queryParams = new URLSearchParams();
    if (request.start_date) queryParams.append('start_date', request.start_date);
    if (request.end_date) queryParams.append('end_date', request.end_date);
    return this.http.get<UsageRangeResponse>(`/v0/orgs/${orgId}/payments/usage/range?${queryParams.toString()}`);
  }

  async createCheckoutSession(orgId: string, planId: string): Promise<PortalSessionResponse> {
    return this.http.post<PortalSessionResponse>(`/v0/orgs/${orgId}/payments/checkout-session`, { plan_id: planId });
  }

  /**
   * Run LLM chat (account level)
   */
  async runLLMChat(request: LLMChatRequest): Promise<LLMChatResponse> {
    return this.http.post('/v0/account/llm/run', request);
  }

  /**
   * Run LLM chat with streaming (account level)
   */
  async runLLMChatStream(
    request: LLMChatRequest,
    onChunk: (chunk: LLMChatStreamChunk | LLMChatStreamError) => void,
    onError?: (error: Error) => void,
    abortSignal?: AbortSignal
  ): Promise<void> {
    const streamingRequest = { ...request, stream: true };
    return this.http.stream<LLMChatStreamChunk | LLMChatStreamError>(
      '/v0/account/llm/run',
      streamingRequest,
      onChunk,
      onError,
      abortSignal
    );
  }

  /**
   * Test embedding model (account level, admin only)
   */
  async testEmbeddingModel(request: LLMEmbeddingTestRequest): Promise<LLMEmbeddingTestResponse> {
    return this.http.post('/v0/account/llm/test/embedding', request);
  }

  /**
   * Get the current HTTP client (for advanced usage)
   */
  getHttpClient(): HttpClient {
    return this.http;
  }
}
