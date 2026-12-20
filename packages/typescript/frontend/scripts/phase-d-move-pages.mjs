#!/usr/bin/env node
/**
 * Move app router page implementations to src/pages and leave Next stubs.
 * Run from packages/typescript/frontend.
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const src = path.join(root, 'src');
const app = path.join(src, 'app');
const pages = path.join(src, 'pages');

/** @type {{ from: string; to: string }[]} */
const MOVES = [
  // settings
  { from: 'settings/page.tsx', to: 'settings/index.tsx' },
  { from: 'settings/teams/page.tsx', to: 'settings/teams.tsx' },
  { from: 'settings/teams/[teamId]/page.tsx', to: 'settings/team-edit.tsx' },
  { from: 'settings/teams/[teamId]/webhooks/page.tsx', to: 'settings/team-webhooks.tsx' },
  { from: 'settings/teams/[teamId]/subscription/page.tsx', to: 'settings/team-subscription.tsx' },
  { from: 'settings/user/profile/page.tsx', to: 'settings/user-profile.tsx' },
  { from: 'settings/user/developer/page.tsx', to: 'settings/user-developer.tsx' },
  { from: 'settings/user/access-tokens/page.tsx', to: 'settings/user-access-tokens.tsx' },
  { from: 'settings/user/developer/account-access-tokens/page.tsx', to: 'settings/developer-account-tokens.tsx' },
  { from: 'settings/user/developer/team-access-tokens/page.tsx', to: 'settings/developer-team-tokens.tsx' },
  { from: 'settings/user/developer/team-webhooks/page.tsx', to: 'settings/developer-team-webhooks.tsx' },
  { from: 'settings/account/users/page.tsx', to: 'settings/account-users.tsx' },
  { from: 'settings/account/users/[userId]/page.tsx', to: 'settings/account-user-detail.tsx' },
  { from: 'settings/account/license/page.tsx', to: 'settings/account-license.tsx' },
  { from: 'settings/account/development/page.tsx', to: 'settings/account-development.tsx' },
  { from: 'settings/account/development/aws-config/page.tsx', to: 'settings/development-aws-config.tsx' },
  { from: 'settings/account/development/aws-credentials/page.tsx', to: 'settings/development-aws-credentials.tsx' },
  { from: 'settings/account/development/azure-config/page.tsx', to: 'settings/development-azure-config.tsx' },
  { from: 'settings/account/development/gcp-config/page.tsx', to: 'settings/development-gcp-config.tsx' },
  { from: 'settings/account/development/worker-settings/page.tsx', to: 'settings/development-worker-settings.tsx' },
  { from: 'settings/account/development/llm-manager/page.tsx', to: 'settings/development-llm-manager.tsx' },
  { from: 'settings/account/development/llm-manager/models/page.tsx', to: 'settings/development-llm-manager-models.tsx' },
  {
    from: 'settings/account/development/llm-manager/providers/[providerName]/page.tsx',
    to: 'settings/development-llm-provider.tsx',
  },
  // team list pages
  { from: 'teams/[teamId]/cases/page.tsx', to: 'teams/cases.tsx' },
  { from: 'teams/[teamId]/cases/[caseId]/page.tsx', to: 'teams/case-detail.tsx' },
  { from: 'teams/[teamId]/cases/[caseId]/edit/page.tsx', to: 'teams/case-update.tsx' },
  { from: 'teams/[teamId]/tags/page.tsx', to: 'teams/tags.tsx' },
  { from: 'teams/[teamId]/tags/[tagId]/page.tsx', to: 'teams/tag-edit.tsx' },
  { from: 'teams/[teamId]/schemas/page.tsx', to: 'teams/schemas.tsx' },
  { from: 'teams/[teamId]/schemas/[schemaRevId]/page.tsx', to: 'teams/schema-edit.tsx' },
  { from: 'teams/[teamId]/schemas/by-id/[schemaId]/page.tsx', to: 'teams/schema-by-id-redirect.tsx' },
  { from: 'teams/[teamId]/prompts/page.tsx', to: 'teams/prompts.tsx' },
  { from: 'teams/[teamId]/prompts/[promptRevId]/page.tsx', to: 'teams/prompt-edit.tsx' },
  { from: 'teams/[teamId]/prompts/by-id/[promptId]/page.tsx', to: 'teams/prompt-by-id-redirect.tsx' },
  { from: 'teams/[teamId]/forms/page.tsx', to: 'teams/forms.tsx' },
  { from: 'teams/[teamId]/forms/[formId]/page.tsx', to: 'teams/form-edit.tsx' },
  { from: 'teams/[teamId]/forms/by-id/[formId]/page.tsx', to: 'teams/form-by-id-redirect.tsx' },
  { from: 'teams/[teamId]/knowledge-bases/page.tsx', to: 'teams/knowledge-bases.tsx' },
  { from: 'teams/[teamId]/models/page.tsx', to: 'teams/models.tsx' },
  { from: 'teams/[teamId]/dashboard/page.tsx', to: 'teams/dashboard.tsx' },
  { from: 'teams/[teamId]/docs/page.tsx', to: 'teams/documents.tsx' },
  { from: 'teams/[teamId]/docs/[id]/page.tsx', to: 'teams/document-viewer.tsx' },
  // team clients (co-located)
  { from: 'teams/[teamId]/upload/UploadPageClient.tsx', to: 'teams/upload-client.tsx' },
  { from: 'teams/[teamId]/docs/DocumentsPageClient.tsx', to: 'teams/documents-client.tsx' },
  { from: 'teams/[teamId]/docs/[id]/PDFViewerClient.tsx', to: 'teams/pdf-viewer-client.tsx' },
  { from: 'teams/[teamId]/flows/FlowsPageClient.tsx', to: 'teams/flows-client.tsx' },
  { from: 'teams/[teamId]/flows/[flowId]/FlowDetailPageClient.tsx', to: 'teams/flow-detail-client.tsx' },
  // misc app pages
  { from: 'dashboard/page.tsx', to: 'dashboard.tsx' },
  { from: 'system/page.tsx', to: 'system.tsx' },
  { from: 'feedback/page.tsx', to: 'feedback.tsx' },
  { from: 'admin/feedback/page.tsx', to: 'admin-feedback.tsx' },
];

function stubExport(importPath) {
  return `export { default } from '${importPath}';\n`;
}

for (const { from, to } of MOVES) {
  const fromAbs = path.join(app, from);
  const toAbs = path.join(pages, to);
  if (!fs.existsSync(fromAbs)) {
    console.warn('skip missing', from);
    continue;
  }
  fs.mkdirSync(path.dirname(toAbs), { recursive: true });
  fs.renameSync(fromAbs, toAbs);
  const importPath = `@/pages/${to.replace(/\.tsx$/, '')}`;
  if (from.endsWith('page.tsx')) {
    fs.writeFileSync(fromAbs, stubExport(importPath));
  }
  console.log('moved', from, '→', to);
}

// flows/upload Next wrappers referenced moved clients
const uploadStub = `'use client';

import UploadPageClient from '@/pages/teams/upload-client';
import { useRouteParams } from '@/utils/useRouteParams';

export default function UploadPage(props: { params: Promise<{ teamId: string }> }) {
  const { teamId } = useRouteParams(props);
  return <UploadPageClient teamId={teamId} />;
}
`;
fs.writeFileSync(path.join(app, 'teams/[teamId]/upload/page.tsx'), uploadStub);

const flowsStub = `'use client';

import FlowsPageClient, { type FlowsTab } from '@/pages/teams/flows-client';
import { useRouteParams } from '@/utils/useRouteParams';
import { useSearchParams } from '@/utils/appRouter';

export default function FlowsPage(props: { params: Promise<{ teamId: string }> }) {
  const { teamId } = useRouteParams(props);
  const searchParams = useSearchParams();
  const rawTab = searchParams.get('tab') || 'flows';
  const tab: FlowsTab =
    rawTab === 'credentials' || rawTab === 'executions' ? rawTab : 'flows';
  const newFlow = searchParams.get('newFlow') === '1';
  const autoCreateCredential =
    searchParams.get('newCredential') === '1' || searchParams.get('bootstrapCredential') === '1';

  return (
    <FlowsPageClient
      teamId={teamId}
      tab={tab}
      newFlow={newFlow}
      autoCreateCredential={autoCreateCredential}
    />
  );
}
`;
fs.writeFileSync(path.join(app, 'teams/[teamId]/flows/page.tsx'), flowsStub);

const flowDetailStub = `'use client';

import FlowDetailPageClient from '@/pages/teams/flow-detail-client';
import { useRouteParams } from '@/utils/useRouteParams';

export default function FlowDetailPage(props: {
  params: Promise<{ teamId: string; flowId: string }>;
}) {
  const { teamId, flowId } = useRouteParams(props);
  return (
    <FlowDetailPageClient
      key={\`\${teamId}:\${flowId}\`}
      teamId={teamId}
      flowId={flowId}
    />
  );
}
`;
fs.writeFileSync(path.join(app, 'teams/[teamId]/flows/[flowId]/page.tsx'), flowDetailStub);

console.log('Phase D page move done');
