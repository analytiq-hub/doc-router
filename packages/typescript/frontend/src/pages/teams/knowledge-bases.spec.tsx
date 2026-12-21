/** @vitest-environment jsdom */
import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { hubKnowledgeBase } from '@/test/fixtures/teamHubRows'
import { expectHubTable, expectRowActionMenu, latestOpenMenu, openRowActionsMenu } from '@/test/teamHubTestUtils'

const listKnowledgeBases = vi.hoisted(() => vi.fn())
const deleteKnowledgeBase = vi.hoisted(() => vi.fn())
const canWrite = vi.hoisted(() => ({ value: true }))

vi.mock('@/utils/api', () => ({
  DocRouterTeamApi: class {
    listKnowledgeBases = listKnowledgeBases
    deleteKnowledgeBase = deleteKnowledgeBase
  },
  DocRouterAccountApi: class {},
  getApiErrorMsg: (err: unknown) => (err instanceof Error ? err.message : 'Error'),
}))

vi.mock('@/hooks/useTeamPermissions', () => ({
  useTeamCapability: () => ({ hasCapability: canWrite.value, loading: false }),
}))

import KnowledgeBasesPage from './knowledge-bases'

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/teams/team-1/knowledge-bases']}>
        <Routes>
          <Route path="/teams/:teamId/knowledge-bases" element={<KnowledgeBasesPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('KnowledgeBasesPage', () => {
  beforeEach(() => {
    canWrite.value = true
    listKnowledgeBases.mockReset()
    deleteKnowledgeBase.mockReset()
    listKnowledgeBases.mockResolvedValue({ knowledge_bases: [hubKnowledgeBase], total_count: 1 })
  })

  afterEach(() => cleanup())

  it('lists knowledge bases with their documents and pages', async () => {
    const { container } = renderPage()
    await screen.findByText(hubKnowledgeBase.name)
    expectHubTable(container, 'Knowledge bases', ['Name', 'Description', 'Documents', 'Pages'], hubKnowledgeBase.name)
    const row = screen.getByText(hubKnowledgeBase.name).closest('tr') as HTMLElement
    expect(within(row).getByText(hubKnowledgeBase.description)).toBeInTheDocument()
    expect(within(row).getByText('3')).toBeInTheDocument()
    expect(within(row).getByText('12')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: hubKnowledgeBase.name })).toHaveAttribute(
      'href',
      '/teams/team-1/knowledge-bases/kb-1',
    )
    expect(listKnowledgeBases).toHaveBeenCalledWith({ limit: 1000 })
  })

  it('offers create, update and delete to builders', async () => {
    const { container } = renderPage()
    await screen.findByText(hubKnowledgeBase.name)
    expect(screen.getByRole('button', { name: /New knowledge base/ })).toBeInTheDocument()
    await expectRowActionMenu(container, hubKnowledgeBase.name, ['Search or ask', 'Update', 'Delete'])
  })

  it('deletes after confirming', async () => {
    deleteKnowledgeBase.mockResolvedValue({ message: 'ok' })
    const { container } = renderPage()
    await screen.findByText(hubKnowledgeBase.name)
    openRowActionsMenu(container, hubKnowledgeBase.name)
    await waitFor(() => expect(latestOpenMenu()).toBeVisible())
    fireEvent.click(within(latestOpenMenu()).getByRole('menuitem', { name: 'Delete' }))
    const dialog = await screen.findByRole('alertdialog')
    expect(within(dialog).getByText(/Delete "FNOL library"\?/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(deleteKnowledgeBase).toHaveBeenCalledWith({ kbId: 'kb-1' }))
  })

  it('shows only the list to readers', async () => {
    canWrite.value = false
    listKnowledgeBases.mockResolvedValue({ knowledge_bases: [], total_count: 0 })
    renderPage()
    expect(await screen.findByText('No knowledge bases yet.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /New knowledge base/ })).not.toBeInTheDocument()
  })
})
