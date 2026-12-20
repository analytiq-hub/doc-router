import { useQuery, useQueryClient, type UseQueryOptions } from '@tanstack/react-query'

import type { ListKnowledgeBasesResponse } from '@docrouter/sdk'

import { DocRouterTeamApi } from '@/utils/api'
import { fetchAllTeamTags } from '@/utils/fetchAllTeamTags'

export const teamKeys = {
  tags: (teamId: string) => ['team', teamId, 'tags'] as const,
  tagList: (teamId: string, params: object) =>
    [...teamKeys.tags(teamId), 'list', params] as const,
  prompts: (teamId: string) => ['team', teamId, 'prompts'] as const,
  promptList: (teamId: string, params: object) =>
    [...teamKeys.prompts(teamId), 'list', params] as const,
  forms: (teamId: string) => ['team', teamId, 'forms'] as const,
  formList: (teamId: string, params: object) =>
    [...teamKeys.forms(teamId), 'list', params] as const,
  schemas: (teamId: string) => ['team', teamId, 'schemas'] as const,
  schemaList: (teamId: string, params: object) =>
    [...teamKeys.schemas(teamId), 'list', params] as const,
  cases: (teamId: string) => ['team', teamId, 'cases'] as const,
  caseList: (teamId: string, params: object) =>
    [...teamKeys.cases(teamId), 'list', params] as const,
  knowledgeBases: (teamId: string) => ['team', teamId, 'knowledge-bases'] as const,
  knowledgeBaseList: (teamId: string, params: object) =>
    [...teamKeys.knowledgeBases(teamId), 'list', params] as const,
  documents: (teamId: string) => ['team', teamId, 'documents'] as const,
  documentList: (teamId: string, params: object) =>
    [...teamKeys.documents(teamId), 'list', params] as const,
}

export type TeamPromptListParams = {
  skip: number
  limit: number
  nameSearch?: string
  sort?: string
  filters?: string
}

export type TeamFormListParams = {
  skip: number
  limit: number
  name_search?: string
  sort?: string
  filters?: string
}

export type TeamSchemaListParams = {
  skip: number
  limit: number
  nameSearch?: string
  sort?: string
  filters?: string
}

export type TeamTagListParams = {
  skip: number
  limit: number
  nameSearch?: string
  sort?: string
  filters?: string
}

export type TeamCaseListParams = {
  skip: number
  limit: number
  caseIdSearch?: string
  tagIds?: string
  metadataSearch?: string
  sort?: string
  filters?: string
}

export type TeamKnowledgeBaseListParams = {
  skip: number
  limit: number
  name_search?: string
  sort?: string
  filters?: string
}

export type TeamDocumentListParams = {
  skip: number
  limit: number
  nameSearch?: string
  tagIds?: string
  metadataSearch?: string
  caseId?: string
  sort?: string
  filters?: string
}

const teamApi = (teamId: string) => new DocRouterTeamApi(teamId)

export function useTeamPrompts(teamId: string, params: TeamPromptListParams) {
  return useQuery({
    queryKey: teamKeys.promptList(teamId, params),
    queryFn: () => teamApi(teamId).listPrompts(params),
    placeholderData: (previous) => previous,
  })
}

export function useTeamForms(teamId: string, params: TeamFormListParams) {
  return useQuery({
    queryKey: teamKeys.formList(teamId, params),
    queryFn: () => teamApi(teamId).listForms(params),
    placeholderData: (previous) => previous,
  })
}

export function useTeamSchemas(teamId: string, params: TeamSchemaListParams) {
  return useQuery({
    queryKey: teamKeys.schemaList(teamId, params),
    queryFn: () => teamApi(teamId).listSchemas(params),
    placeholderData: (previous) => previous,
  })
}

export function useTeamTags(teamId: string, params: TeamTagListParams, enabled = true) {
  return useQuery({
    queryKey: teamKeys.tagList(teamId, params),
    queryFn: () => teamApi(teamId).listTags(params),
    placeholderData: (previous) => previous,
    enabled,
  })
}

/** All team tags (paginated client-side; API max limit is 100). */
export function useTeamAllTags(teamId: string, enabled = true) {
  return useQuery({
    queryKey: [...teamKeys.tags(teamId), 'all'] as const,
    queryFn: () => fetchAllTeamTags(teamApi(teamId)),
    enabled,
  })
}

export function useTeamCases(teamId: string, params: TeamCaseListParams) {
  return useQuery({
    queryKey: teamKeys.caseList(teamId, params),
    queryFn: () => teamApi(teamId).listCases(params),
    placeholderData: (previous) => previous,
  })
}

export function useTeamKnowledgeBases(
  teamId: string,
  params: TeamKnowledgeBaseListParams,
  options?: Pick<UseQueryOptions<ListKnowledgeBasesResponse>, 'refetchInterval' | 'refetchOnWindowFocus'>,
) {
  return useQuery({
    queryKey: teamKeys.knowledgeBaseList(teamId, params),
    queryFn: () => teamApi(teamId).listKnowledgeBases(params),
    placeholderData: (previous) => previous,
    ...options,
  })
}

export function useTeamDocuments(teamId: string, params: TeamDocumentListParams) {
  return useQuery({
    queryKey: teamKeys.documentList(teamId, params),
    queryFn: () => teamApi(teamId).listDocuments(params),
    placeholderData: (previous) => previous,
  })
}

export type TeamKBDocumentsParams = {
  skip: number
  limit: number
}

export function useTeamKBDocuments(teamId: string, kbId: string, params: TeamKBDocumentsParams) {
  return useQuery({
    queryKey: [...teamKeys.knowledgeBases(teamId), kbId, 'documents', params] as const,
    queryFn: () => teamApi(teamId).listKBDocuments({ kbId, skip: params.skip, limit: params.limit }),
    placeholderData: (previous) => previous,
    enabled: Boolean(kbId),
  })
}

export function useInvalidateTeamLists(teamId: string) {
  const client = useQueryClient()
  return {
    prompts: () => client.invalidateQueries({ queryKey: teamKeys.prompts(teamId) }),
    forms: () => client.invalidateQueries({ queryKey: teamKeys.forms(teamId) }),
    schemas: () => client.invalidateQueries({ queryKey: teamKeys.schemas(teamId) }),
    tags: () => client.invalidateQueries({ queryKey: teamKeys.tags(teamId) }),
    cases: () => client.invalidateQueries({ queryKey: teamKeys.cases(teamId) }),
    knowledgeBases: () => client.invalidateQueries({ queryKey: teamKeys.knowledgeBases(teamId) }),
    documents: () => client.invalidateQueries({ queryKey: teamKeys.documents(teamId) }),
  }
}
