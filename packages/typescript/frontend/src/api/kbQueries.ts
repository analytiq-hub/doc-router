import { useMemo } from 'react'
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import type {
  KbConfig,
  KbDocumentState,
  KbKeptTag,
  KbScope,
  KnowledgeBase,
  KnowledgeBaseConfig,
  UpdateTeamRequest,
} from '@docrouter/sdk'

import { useTeam } from '@/contexts/TeamContext'
import { DocRouterAccountApi, DocRouterTeamApi } from '@/utils/api'

/** The knowledge base's query keys (docs/knowledge_base_scope_plan.md), in the style of `teamKeys`
 * (`knowledgeBases` is `teamKeys.knowledgeBases`, so invalidating either refreshes both). */
export const kbKeys = {
  knowledgeBases: (teamId: string) => ['team', teamId, 'knowledge-bases'] as const,
  knowledgeBase: (teamId: string, kbId: string) => [...kbKeys.knowledgeBases(teamId), 'one', kbId] as const,
  knowledge: (teamId: string) => ['team', teamId, 'knowledge'] as const,
  coverage: (teamId: string, scope: KbScope | null) => [...kbKeys.knowledge(teamId), 'coverage', scope] as const,
  keptTags: (teamId: string) => [...kbKeys.knowledge(teamId), 'kept-tags'] as const,
  documentIndex: (teamId: string, documentId: string) =>
    [...kbKeys.knowledge(teamId), 'index', documentId] as const,
  passages: (teamId: string, documentId: string) => [...kbKeys.knowledge(teamId), 'passages', documentId] as const,
  documents: (teamId: string, kbId: string, states: KbDocumentState[], skip: number) =>
    [...kbKeys.knowledge(teamId), 'documents', kbId, states, skip] as const,
  team: (teamId: string) => ['team', teamId, 'kb-settings'] as const,
  cases: (teamId: string, search: string) => ['team', teamId, 'cases', 'picker', search] as const,
}

/** The team's API client, made once per team. */
export function useKbTeamApi(teamId: string) {
  return useMemo(() => new DocRouterTeamApi(teamId), [teamId])
}

/** A knowledge base to save: a new one, or `existingId`'s changes. */
export type KnowledgeBaseSave = Required<Pick<KnowledgeBaseConfig, 'name' | 'description' | 'system_prompt' | 'model'>> & {
  scope: KbScope
  existingId?: string
}

/** The team's knowledge bases (saved scopes). */
export function useKnowledgeBases(teamId: string) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: [...kbKeys.knowledgeBases(teamId), 'all'] as const,
    queryFn: () => api.listKnowledgeBases({ limit: 1000 }),
  })
}

export function useKnowledgeBase(teamId: string, kbId: string) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: kbKeys.knowledgeBase(teamId, kbId),
    queryFn: () => api.getKnowledgeBase({ kbId }),
    enabled: Boolean(kbId),
    retry: false,
  })
}

export function useSaveKnowledgeBase(teamId: string) {
  const api = useKbTeamApi(teamId)
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ existingId, ...body }: KnowledgeBaseSave): Promise<KnowledgeBase> =>
      existingId ? api.updateKnowledgeBase({ kbId: existingId, update: body }) : api.createKnowledgeBase({ kb: body }),
    onSuccess: () => client.invalidateQueries({ queryKey: kbKeys.knowledgeBases(teamId) }),
  })
}

export function useDeleteKnowledgeBase(teamId: string) {
  const api = useKbTeamApi(teamId)
  const client = useQueryClient()
  return useMutation({
    mutationFn: (kbId: string) => api.deleteKnowledgeBase({ kbId }),
    onSuccess: () => client.invalidateQueries({ queryKey: kbKeys.knowledgeBases(teamId) }),
  })
}

/** The best passages of a scope for a query (by meaning and by words). */
export function useKbSearch(teamId: string) {
  const api = useKbTeamApi(teamId)
  return useMutation({
    mutationFn: (body: { query: string; scope: KbScope; top_k?: number; skip?: number }) => api.searchKnowledge(body),
  })
}

/** How much of a scope is searchable; it refreshes while documents are being indexed. */
export function useKbCoverage(teamId: string, scope: KbScope | null) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: kbKeys.coverage(teamId, scope),
    queryFn: () => api.knowledgeCoverage(scope as KbScope),
    enabled: scope !== null,
    refetchInterval: (query) => ((query.state.data?.documents.indexing ?? 0) > 0 ? 3000 : false),
  })
}

/** Make a scope searchable: index what it is missing. `confirm` after being asked about OCR. */
export function useKbPrepare(teamId: string) {
  const api = useKbTeamApi(teamId)
  const client = useQueryClient()
  return useMutation({
    mutationFn: (body: { scope: KbScope; confirm?: boolean }) => api.prepareKnowledge(body.scope, body.confirm ?? false),
    onSuccess: () => client.invalidateQueries({ queryKey: kbKeys.knowledge(teamId) }),
  })
}

/** Each kept tag's documents and pages: tagged, kept indexed, waiting. */
export function useKeptTags(teamId: string, enabled = true) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: kbKeys.keptTags(teamId),
    queryFn: () => api.getKeptTags(),
    enabled,
  })
}

/** What keeping a tag with a page limit would do. */
export function usePreviewKeptTag(teamId: string) {
  const api = useKbTeamApi(teamId)
  return useMutation({
    mutationFn: (body: { tag_id: string; page_limit?: number | null }) => api.previewKeptTag(body.tag_id, body.page_limit),
  })
}

/** Set the kept tags (the whole list); `confirm` after being asked about OCR. */
export function useSaveKeptTags(teamId: string) {
  const api = useKbTeamApi(teamId)
  const client = useQueryClient()
  const { refreshTeams } = useTeam()
  return useMutation({
    mutationFn: (body: { kept_tags: KbKeptTag[]; confirm?: boolean }) => api.setKeptTags(body.kept_tags, body.confirm ?? false),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: kbKeys.knowledge(teamId) })
      void client.invalidateQueries({ queryKey: kbKeys.team(teamId) })
      void refreshTeams()
    },
  })
}

/** A document's index; it refreshes while it is being made. */
export function useDocumentIndex(teamId: string, documentId: string, enabled = true) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: kbKeys.documentIndex(teamId, documentId),
    queryFn: () => api.getDocumentIndex(documentId),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.status === 'queued' || query.state.data?.status === 'running' ? 2000 : false,
  })
}

const PASSAGES_PAGE = 50

/** A document's passages as the index holds them, a page at a time (`fetchNextPage` for more). */
export function useDocumentPassages(teamId: string, documentId: string, enabled = true) {
  const api = useKbTeamApi(teamId)
  return useInfiniteQuery({
    queryKey: kbKeys.passages(teamId, documentId),
    queryFn: ({ pageParam }) => api.getDocumentPassages(documentId, { skip: pageParam, limit: PASSAGES_PAGE }),
    initialPageParam: 0,
    getNextPageParam: (last) => (last.skip + last.passages.length < last.total_count ? last.skip + last.passages.length : undefined),
    enabled,
  })
}

/** The documents a knowledge base's scope matches, with their index states; it refreshes while
 * some are being indexed. */
export function useKnowledgeBaseDocuments(teamId: string, kbId: string, states: KbDocumentState[], skip: number, limit: number) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: kbKeys.documents(teamId, kbId, states, skip),
    queryFn: () => api.listKnowledgeBaseDocuments(kbId, { states, skip, limit }),
    placeholderData: keepPreviousData,
    refetchInterval: (query) => ((query.state.data?.counts.indexing ?? 0) > 0 ? 3000 : false),
  })
}

/** Queue a document's index (`force` makes its passages again). */
export function useIndexDocument(teamId: string) {
  const api = useKbTeamApi(teamId)
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ documentId, force }: { documentId: string; force?: boolean }) => api.indexDocument(documentId, force ?? false),
    onSuccess: (_data, { documentId }) => {
      void client.invalidateQueries({ queryKey: kbKeys.documentIndex(teamId, documentId) })
      void client.invalidateQueries({ queryKey: [...kbKeys.knowledge(teamId), 'documents'] })
    },
  })
}

/** The team with its knowledge base settings (`kb_config`) and what they offer (`kb_catalog`). */
export function useKbTeam(teamId: string) {
  const api = useMemo(() => new DocRouterAccountApi(), [])
  return useQuery({
    queryKey: kbKeys.team(teamId),
    queryFn: () => api.getTeam(teamId),
    enabled: Boolean(teamId),
  })
}

/** Save the team's knowledge base settings (merged over what is stored; not the kept tags). */
export function useUpdateKbConfig(teamId: string) {
  const api = useMemo(() => new DocRouterAccountApi(), [])
  const client = useQueryClient()
  const { refreshTeams } = useTeam()
  return useMutation({
    mutationFn: (kbConfig: Partial<Omit<KbConfig, 'kept_tags'>>) =>
      api.updateTeam(teamId, { kb_config: kbConfig } as UpdateTeamRequest),
    onSuccess: (team) => {
      client.setQueryData(kbKeys.team(teamId), team)
      void client.invalidateQueries({ queryKey: kbKeys.knowledge(teamId) })
      void refreshTeams()
    },
  })
}

/** One embedding of a sample text, to check a knowledge base model (site admins). */
export function useTestEmbedding() {
  const api = useMemo(() => new DocRouterAccountApi(), [])
  return useMutation({
    mutationFn: (body: { model: string; input: string }) => api.testEmbeddingModel(body),
  })
}

/** The chat models the team can use, and its default. */
export function useKbChatModels(teamId: string) {
  const api = useKbTeamApi(teamId)
  return useQuery({
    queryKey: ['team', teamId, 'llm-chat-models'] as const,
    queryFn: () => api.listLLMModels({ excludeEmbeddings: true }),
  })
}
