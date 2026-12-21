import type { ComponentType } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';

import CasesPage from '@/pages/teams/cases';
import CaseDetailPage from '@/pages/teams/case-detail';
import CaseUpdatePage from '@/pages/teams/case-update';
import TagsPage from '@/pages/teams/tags';
import TagEditPage from '@/pages/teams/tag-edit';
import SchemasPage from '@/pages/teams/schemas';
import SchemaEditPage from '@/pages/teams/schema-edit';
import SchemaByIdRedirectPage from '@/pages/teams/schema-by-id-redirect';
import PromptsPage from '@/pages/teams/prompts';
import PromptEditPage from '@/pages/teams/prompt-edit';
import PromptByIdRedirectPage from '@/pages/teams/prompt-by-id-redirect';
import FormsPage from '@/pages/teams/forms';
import FormEditPage from '@/pages/teams/form-edit';
import FormByIdRedirectPage from '@/pages/teams/form-by-id-redirect';
import KnowledgeBasesPage from '@/pages/teams/knowledge-bases';
import KnowledgeBaseDetailPage from '@/pages/teams/knowledge-base-detail';
import SearchPage from '@/pages/teams/search';
import ModelsPage from '@/pages/teams/models';
import UploadPageClient from '@/pages/teams/upload-client';
import FlowsPageClient, { type FlowsTab } from '@/pages/teams/flows-client';
import FlowDetailPageClient from '@/pages/teams/flow-detail-client';

import { withRouteParams } from './withRouteParams';

function withTeamParams(Page: ComponentType<{ params: Promise<{ teamId: string }> }>) {
  return withRouteParams(['teamId'], Page);
}

export const TeamCases = withTeamParams(CasesPage);
export const TeamCaseDetail = withRouteParams(
  ['teamId', 'caseId'],
  CaseDetailPage,
);
export const TeamCaseUpdate = CaseUpdatePage;
export const TeamTags = withTeamParams(TagsPage);
export const TeamTagEdit = TagEditPage;
export const TeamSchemas = withTeamParams(SchemasPage);
export const TeamSchemaEdit = SchemaEditPage;
export const TeamSchemaByIdRedirect = withRouteParams(
  ['teamId', 'schemaId'],
  SchemaByIdRedirectPage,
);
export const TeamPrompts = withTeamParams(PromptsPage);
export const TeamPromptEdit = PromptEditPage;
export const TeamPromptByIdRedirect = withRouteParams(
  ['teamId', 'promptId'],
  PromptByIdRedirectPage,
);
export const TeamForms = withTeamParams(FormsPage);
export const TeamFormEdit = FormEditPage;
export const TeamFormByIdRedirect = withRouteParams(
  ['teamId', 'formId'],
  FormByIdRedirectPage,
);
export const TeamKnowledgeBases = KnowledgeBasesPage;
export const TeamKnowledgeBaseDetail = KnowledgeBaseDetailPage;
export const TeamSearch = SearchPage;
export const TeamModels = withTeamParams(ModelsPage);

export function TeamUpload() {
  const { teamId } = useParams();
  if (!teamId) return null;
  return <UploadPageClient teamId={teamId} />;
}

export function TeamFlows() {
  const { teamId } = useParams();
  const [searchParams] = useSearchParams();
  if (!teamId) return null;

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

export function TeamFlowDetail() {
  const { teamId, flowId } = useParams();
  if (!teamId || !flowId) return null;
  return (
    <FlowDetailPageClient
      key={`${teamId}:${flowId}`}
      teamId={teamId}
      flowId={flowId}
    />
  );
}
