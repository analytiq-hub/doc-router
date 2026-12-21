/** @vitest-environment jsdom */
import '@testing-library/jest-dom/vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const listKnowledgeBaseDocuments = vi.hoisted(() => vi.fn())
const getDocumentPassages = vi.hoisted(() => vi.fn())

vi.mock('@/utils/api', () => ({
  DocRouterTeamApi: class {
    listKnowledgeBaseDocuments = listKnowledgeBaseDocuments
    getDocumentPassages = getDocumentPassages
  },
  DocRouterAccountApi: class {},
  getApiErrorMsg: (err: unknown) => (err instanceof Error ? err.message : 'Error'),
}))

import { KnowledgeDocuments } from './KnowledgeDocuments'

const counts = { indexed: 1, indexing: 0, failed: 1, not_indexed: 0, skipped: 0, not_ready: 0 }
const doc = (id: string, name: string, extra: object) => ({
  document_id: id,
  document_name: name,
  case_id: null,
  upload_date: null,
  page_count: 3,
  status_detail: null,
  error: null,
  chunk_count: null,
  completed_at: null,
  ...extra,
})

function renderTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <KnowledgeDocuments teamId="team-1" knowledgeBaseId="kb-1" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('KnowledgeDocuments', () => {
  beforeEach(() => {
    listKnowledgeBaseDocuments.mockReset()
    getDocumentPassages.mockReset()
    listKnowledgeBaseDocuments.mockResolvedValue({
      documents: [
        doc('d1', 'policy.pdf', { state: 'indexed', chunk_count: 2 }),
        doc('d2', 'broken.pdf', { state: 'failed', error: 'OCR failed' }),
      ],
      total_count: 2,
      counts,
      skip: 0,
      limit: 50,
    })
    getDocumentPassages.mockResolvedValue({
      document_id: 'd1',
      passages: [
        { chunk_index: 0, content: 'Water damage is covered.', token_count: 6, page_start: 1, page_end: 1, heading_path: 'Coverage', chunk_type: 'prose' },
        { chunk_index: 1, content: 'Fire is excluded.', token_count: 4, page_start: 2, page_end: 3, heading_path: null, chunk_type: 'table' },
      ],
      total_count: 2,
      skip: 0,
      limit: 50,
    })
  })

  afterEach(() => cleanup())

  it('lists the documents with their states, errors and passages', async () => {
    renderTab()
    const table = await screen.findByRole('table', { name: 'Documents' })
    const policy = within(table).getByText('policy.pdf').closest('tr') as HTMLElement
    expect(within(policy).getByText('Searchable')).toBeInTheDocument()
    expect(within(table).getByRole('link', { name: 'policy.pdf' })).toHaveAttribute('href', '/teams/team-1/docs/d1')
    const broken = within(table).getByText('broken.pdf').closest('tr') as HTMLElement
    expect(within(broken).getByText('Failed')).toBeInTheDocument()
    expect(within(broken).getByText('OCR failed')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'All (2)' })).toBeInTheDocument()
    expect(listKnowledgeBaseDocuments).toHaveBeenCalledWith('kb-1', { states: [], skip: 0, limit: 50 })
  })

  it('filters by state', async () => {
    renderTab()
    await screen.findByRole('table', { name: 'Documents' })
    fireEvent.click(screen.getByRole('button', { name: 'Failed (1)' }))
    await waitFor(() => expect(listKnowledgeBaseDocuments).toHaveBeenLastCalledWith('kb-1', { states: ['failed'], skip: 0, limit: 50 }))
  })

  it("opens a document's passages, each linking to its page", async () => {
    renderTab()
    const table = await screen.findByRole('table', { name: 'Documents' })
    const policy = within(table).getByText('policy.pdf').closest('tr') as HTMLElement
    fireEvent.click(within(policy).getByRole('button', { name: '2' }))
    const list = await screen.findByRole('list', { name: 'Passages' })
    expect(within(list).getByText('Water damage is covered.')).toBeInTheDocument()
    expect(within(list).getByText('Passage 2 of 2')).toBeInTheDocument() // each passage's header says which it is
    expect(within(list).getByText('Coverage')).toBeInTheDocument()
    expect(within(list).getByText('table')).toBeInTheDocument()
    expect(within(list).getByRole('link', { name: 'Pages 2 to 3' })).toHaveAttribute('href', '/teams/team-1/docs/d1?page=2')
    expect(getDocumentPassages).toHaveBeenCalledWith('d1', { skip: 0, limit: 50 })
  })
})
