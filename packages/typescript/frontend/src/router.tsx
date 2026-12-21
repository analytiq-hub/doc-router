import { createBrowserRouter, Navigate, Outlet, type RouteObject } from 'react-router-dom';

import Layout from '@/components/Layout';
import { lazyNamedRoute, lazyRoute } from '@/vite/lazyRoute';
import { RequireAuth } from '@/vite/RequireAuth';
import { RouterProviders } from '@/vite/RouterProviders';
import { TeamLayout } from '@/vite/TeamLayout';
import { SettingsAppLayout } from '@/vite/SettingsAppLayout';

const teamChildRoutes: RouteObject[] = [
  { index: true, element: <Navigate to="dashboard" replace /> },
  { path: 'dashboard', element: lazyNamedRoute(() => import('@/vite/TeamDashboard'), 'TeamDashboard') },
  { path: 'docs', element: lazyNamedRoute(() => import('@/vite/TeamDocuments'), 'TeamDocuments') },
  { path: 'docs/:id', element: lazyNamedRoute(() => import('@/vite/TeamDocumentViewer'), 'TeamDocumentViewer') },
  { path: 'upload', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamUpload') },
  { path: 'cases', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamCases') },
  { path: 'cases/:caseId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamCaseDetail') },
  { path: 'cases/:caseId/update', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamCaseUpdate') },
  { path: 'tags', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamTags') },
  { path: 'tags/:tagId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamTagEdit') },
  { path: 'schemas', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamSchemas') },
  { path: 'schemas/by-id/:schemaId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamSchemaByIdRedirect') },
  { path: 'schemas/:schemaRevId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamSchemaEdit') },
  { path: 'prompts', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamPrompts') },
  { path: 'prompts/by-id/:promptId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamPromptByIdRedirect') },
  { path: 'prompts/:promptRevId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamPromptEdit') },
  { path: 'forms', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamForms') },
  { path: 'forms/by-id/:formId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamFormByIdRedirect') },
  { path: 'forms/:formId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamFormEdit') },
  { path: 'knowledge-bases', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamKnowledgeBases') },
  { path: 'knowledge-bases/:kbId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamKnowledgeBaseDetail') },
  { path: 'search', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamSearch') },
  { path: 'models', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamModels') },
  { path: 'flows', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamFlows') },
  { path: 'flows/:flowId', element: lazyNamedRoute(() => import('@/vite/teamPages'), 'TeamFlowDetail') },
  { path: '*', element: lazyNamedRoute(() => import('@/vite/pages/TeamPlaceholder'), 'TeamPlaceholderPage') },
];

const settingsChildRoutes: RouteObject[] = [
  { index: true, element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsIndex') },
  { path: 'teams', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeams') },
  { path: 'teams/:teamId', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeamEdit') },
  { path: 'teams/:teamId/users', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeamUsers') },
  { path: 'teams/:teamId/ocr', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeamOcr') },
  { path: 'teams/:teamId/knowledge-base', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeamKnowledgeBase') },
  { path: 'teams/:teamId/webhooks', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeamWebhooks') },
  { path: 'teams/:teamId/subscription', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsTeamSubscription') },
  { path: 'user/profile', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsUserProfile') },
  { path: 'user/developer', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsUserDeveloper') },
  { path: 'user/access-tokens', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsUserAccessTokens') },
  { path: 'user/developer/account-access-tokens', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDeveloperAccountTokens') },
  { path: 'user/developer/team-access-tokens', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDeveloperTeamTokens') },
  { path: 'user/developer/team-webhooks', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDeveloperTeamWebhooks') },
  { path: 'account/users', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountUsers') },
  { path: 'account/users/:userId', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountUserDetail') },
  { path: 'account/license', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountLicense') },
  { path: 'account/email', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountEmail') },
  { path: 'account/development', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountDevelopment') },
  { path: 'account/development/aws-config', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentAwsConfig') },
  { path: 'account/development/aws-credentials', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentAwsCredentials') },
  { path: 'account/development/azure-config', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentAzureConfig') },
  { path: 'account/development/gcp-config', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentGcpConfig') },
  { path: 'account/queues', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountQueues') },
  { path: 'account/limits', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsAccountLimits') },
  { path: 'account/development/worker-settings', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentWorkerSettings') },
  { path: 'account/development/llm-manager', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentLlmManager') },
  { path: 'account/development/llm-manager/models', element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentLlmManagerModels') },
  {
    path: 'account/development/llm-manager/providers/:providerName',
    element: lazyNamedRoute(() => import('@/vite/settingsPages'), 'SettingsDevelopmentLlmProvider'),
  },
];

export const routes: RouteObject[] = [
  {
    element: <RouterProviders />,
    children: [
      { path: '/auth/signin', element: lazyNamedRoute(() => import('@/vite/pages/SignIn'), 'SignInPage') },
      { path: '/auth/complete', element: lazyNamedRoute(() => import('@/vite/pages/AuthComplete'), 'AuthCompletePage') },
      { path: '/auth/change-password', element: lazyNamedRoute(() => import('@/vite/pages/ChangePassword'), 'ChangePasswordPage') },
      { path: '/auth/confirm-email-change', element: lazyNamedRoute(() => import('@/vite/pages/ConfirmEmailChange'), 'ConfirmEmailChangePage') },
      { path: '/auth/accept-invitation', element: lazyRoute(() => import('@/pages/auth/accept-invitation')) },
      { path: '/auth/verify-email', element: lazyRoute(() => import('@/pages/auth/verify-email')) },
      { path: '/verify-email', element: lazyRoute(() => import('@/pages/verify-email')) },
      { path: '/oauth/flow-callback', element: lazyRoute(() => import('@/pages/oauth/flow-callback')) },
      {
        path: '/dev/ui-kit',
        element: lazyNamedRoute(() => import('@/vite/pages/UiKitDemo'), 'UiKitDemoPage'),
      },
      {
        path: '/',
        element: <Outlet />,
        children: [
          { index: true, element: lazyNamedRoute(() => import('@/vite/pages/Home'), 'HomePage') },
          { path: 'system', element: lazyNamedRoute(() => import('@/vite/pages/System'), 'SystemPage') },
          {
            element: <RequireAuth />,
            children: [
              { path: 'dashboard', element: lazyNamedRoute(() => import('@/vite/pages/Dashboard'), 'DashboardPage') },
              { path: 'feedback', element: lazyNamedRoute(() => import('@/vite/pages/Feedback'), 'FeedbackPage') },
              { path: 'admin/feedback', element: lazyNamedRoute(() => import('@/vite/pages/AdminFeedback'), 'AdminFeedbackPage') },
              {
                path: 'teams/:teamId',
                element: <TeamLayout />,
                children: teamChildRoutes,
              },
              {
                path: 'settings',
                element: <SettingsAppLayout />,
                children: settingsChildRoutes,
              },
              {
                path: '*',
                element: (
                  <Layout>
                    <main className="mx-auto max-w-lg p-6 text-sm text-gray-600">
                      No route matches this path in the SPA.
                    </main>
                  </Layout>
                ),
              },
            ],
          },
        ],
      },
    ],
  },
];

export const router = createBrowserRouter(routes);
