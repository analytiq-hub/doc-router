/** @vitest-environment jsdom */
import { cleanup, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { listQueryResult, TEAM_HUB_ID, teamHubQueryData, renderTeamHub } from '@/test/teamHubHarness'
import {
  hubForm,
  hubPrompt,
  hubSchema,
  hubTag,
} from '@/test/fixtures/teamHubRows'

const useTeamCapabilityMock = vi.hoisted(() =>
  vi.fn(() => ({
    hasCapability: true,
    loading: false,
  })),
)

const searchParamsMock = vi.hoisted(() => ({
  params: new URLSearchParams(),
}))

const routeParamsMock = vi.hoisted(() => ({
  teamId: 'team-hub-test',
  tagId: 'tag-1',
  promptRevId: 'prompt-rev-1',
  schemaRevId: 'schema-rev-1',
  formId: 'form-1',
  id: 'doc-1',
}))

vi.mock('@/hooks/useTeamPermissions', () => ({
  useTeamCapability: (...args: unknown[]) => useTeamCapabilityMock(...args),
  useTeamCapabilityTabGuard: vi.fn(),
  useTeamCapabilityRouteGuard: () => ({ blocked: false, loading: false }),
}))

vi.mock('@/utils/appRouter', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => searchParamsMock.params,
  useParams: () => routeParamsMock,
}))

vi.mock('@/components/doc/DocumentViewerPage', () => ({
  default: ({ teamId, id }: { teamId: string; id: string }) => (
    <div data-testid="document-viewer-stub">
      {teamId}:{id}
    </div>
  ),
}))

vi.mock('@/utils/api', () => ({
  DocRouterTeamApi: class {
    getTag = vi.fn().mockResolvedValue(hubTag)
    getSchema = vi.fn().mockResolvedValue(hubSchema)
    getPrompt = vi.fn().mockResolvedValue(hubPrompt)
    getForm = vi.fn().mockResolvedValue({
      form_id: hubForm.form_id,
      form_revid: 'form-1',
      name: hubForm.name,
      form_version: hubForm.form_version,
      tag_ids: hubForm.tag_ids,
      fields: [],
      created_at: hubForm.created_at,
    })
    listTags = vi.fn().mockResolvedValue({ tags: [hubTag], total_count: 1 })
    listLLMModels = vi.fn().mockResolvedValue({ models: [], providers: [], default_model: null })
    listSchemaVersions = vi.fn().mockResolvedValue({ schemas: [hubSchema] })
    listPromptVersions = vi.fn().mockResolvedValue({ prompts: [hubPrompt] })
    listFormVersions = vi.fn().mockResolvedValue({
      forms: [
        {
          form_id: hubForm.form_id,
          form_revid: 'form-1',
          name: hubForm.name,
          form_version: hubForm.form_version,
          tag_ids: hubForm.tag_ids,
          fields: [],
          created_at: hubForm.created_at,
        },
      ],
    })
  },
  DocRouterAccountApi: class {
    getUser = vi.fn().mockResolvedValue({ name: 'Test User' })
    listLLMModels = vi.fn().mockResolvedValue({
      chat_models: [{ litellm_model: 'gpt-4.1-mini' }],
      embedding_models: [{ litellm_model: 'text-embedding-3-small' }],
    })
  },
  getApiErrorMsg: () => '',
}))

vi.mock('@/api/teamQueries', () => ({
  useTeamTags: () => listQueryResult(teamHubQueryData.tags),
  useTeamAllTags: () => listQueryResult(teamHubQueryData.allTags),
  useTeamSchemas: () => listQueryResult(teamHubQueryData.schemas),
  useInvalidateTeamLists: () => ({
    knowledgeBases: vi.fn(),
    tags: vi.fn(),
    schemas: vi.fn(),
    prompts: vi.fn(),
    forms: vi.fn(),
  }),
}))

import TagEditPage from '@/pages/teams/tag-edit'
import SchemaEditPage from '@/pages/teams/schema-edit'
import PromptEditPage from '@/pages/teams/prompt-edit'
import FormEditPage from '@/pages/teams/form-edit'
import TeamDocumentPage from '@/pages/teams/document-viewer'

describe('team hub detail routes', () => {
  afterEach(() => {
    cleanup()
    searchParamsMock.params = new URLSearchParams()
  })

  beforeEach(() => {
    useTeamCapabilityMock.mockImplementation(() => ({
      hasCapability: true,
      loading: false,
    }))
  })

  describe('Config edit routes', () => {
    it('renders tag edit after load', async () => {
      const { container } = renderTeamHub(<TagEditPage />)
      await waitFor(() => {
        expect(within(container).getByText('Edit tag')).toBeInTheDocument()
      })
      expect(within(container).getByRole('button', { name: '← Back to Tags' })).toBeInTheDocument()
    })

    it('renders schema edit after load', async () => {
      const { container } = renderTeamHub(<SchemaEditPage />)
      await waitFor(() => {
        expect(within(container).getByText('Edit Schema')).toBeInTheDocument()
      })
      expect(within(container).getByRole('button', { name: '← Back to Schemas' })).toBeInTheDocument()
    })

    it('renders prompt edit after load', async () => {
      const { container } = renderTeamHub(<PromptEditPage />)
      await waitFor(() => {
        expect(within(container).getByText('Edit Prompt')).toBeInTheDocument()
      })
      expect(within(container).getByRole('button', { name: '← Back to Prompts' })).toBeInTheDocument()
    })

    it('renders form edit after load', async () => {
      const { container } = renderTeamHub(<FormEditPage />)
      await waitFor(() => {
        expect(within(container).getByText('Edit Form')).toBeInTheDocument()
      })
      expect(within(container).getByRole('button', { name: '← Back to Forms' })).toBeInTheDocument()
    })
  })

  describe('Document viewer route', () => {
    it('forwards team and document id to the viewer page', () => {
      const { container } = renderTeamHub(
        <TeamDocumentPage
          params={Promise.resolve({ teamId: TEAM_HUB_ID, id: 'doc-1' })}
          teamId={TEAM_HUB_ID}
          id="doc-1"
        />,
      )
      expect(within(container).getByTestId('document-viewer-stub')).toHaveTextContent(`${TEAM_HUB_ID}:doc-1`)
    })
  })
})