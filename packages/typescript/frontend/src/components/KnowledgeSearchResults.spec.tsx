/** @vitest-environment jsdom */
import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'

import type { KbSearchResult } from '@docrouter/sdk'

import { KnowledgeSearchResults, groupResults } from './KnowledgeSearchResults'

const r = (extra: Partial<KbSearchResult>): KbSearchResult => ({
  content: 'text',
  source: 'policy.pdf',
  document_id: 'd1',
  relevance: null,
  chunk_index: 0,
  is_matched: false,
  page_start: 1,
  page_end: 1,
  heading_path: null,
  chunk_type: 'prose',
  case_id: null,
  rank: null,
  neighbor_of: null,
  matched_by: [],
  ...extra,
})

const long = ['Intro line.', '', '', '', ...Array.from({ length: 20 }, (_, i) => `Filler ${i}.`), 'The deductible is 500 dollars.', 'Last.'].join('\n')
const results: KbSearchResult[] = [
  r({ chunk_index: 4, neighbor_of: 1, content: 'Before the match.' }),
  r({ chunk_index: 5, is_matched: true, rank: 1, relevance: 0.03, matched_by: ['lexical', 'semantic'], content: long, page_start: 3 }),
  r({ chunk_index: 6, neighbor_of: 1, content: 'After the match.' }),
  r({ document_id: 'd2', source: 'other.pdf', chunk_index: 0, is_matched: true, rank: 2, matched_by: ['semantic'], content: 'Nothing in common.' }),
]

function renderResults() {
  return render(
    <MemoryRouter>
      <KnowledgeSearchResults teamId="t1" query="What is the deductible?" results={results} />
    </MemoryRouter>,
  )
}

describe('KnowledgeSearchResults', () => {
  afterEach(() => cleanup())

  it('groups each match with its neighbours, best first', () => {
    const groups = groupResults(results)
    expect(groups.map((g) => [g.match.rank, g.before.map((b) => b.chunk_index), g.after.map((a) => a.chunk_index)])).toEqual([
      [1, [4], [6]],
      [2, [], []],
    ])
  })

  it('shows one card per match: rank, why it was found, the page, and the words marked around the first', () => {
    renderResults()
    expect(screen.getByText('2 matches for “What is the deductible?”.')).toBeInTheDocument()
    const [first, second] = within(screen.getByRole('list', { name: 'Search results' })).getAllByRole('listitem')
    expect(within(first).getByText('#1')).toBeInTheDocument()
    expect(within(first).getByText('Words + meaning')).toBeInTheDocument()
    expect(within(first).getByRole('link', { name: 'policy.pdf' })).toHaveAttribute('href', '/teams/t1/docs/d1?page=3')
    expect(within(first).getByText('deductible').tagName).toBe('MARK')
    // The stretch around the word, not the first lines; blank lines squeezed.
    const passage = within(first).getByLabelText('Passage 1')
    expect(passage).not.toHaveTextContent('Intro line.')
    expect(passage.textContent).toContain('…')
    expect(within(second).getByText('Meaning')).toBeInTheDocument()
    expect(within(second).queryByRole('mark')).toBeNull()
    expect(screen.queryByText('Before the match.')).toBeNull() // neighbours folded in
  })

  it('opens the whole passage and the text before and after', () => {
    renderResults()
    const first = within(screen.getByRole('list', { name: 'Search results' })).getAllByRole('listitem')[0]
    fireEvent.click(within(first).getByRole('button', { name: 'Show whole passage' }))
    expect(within(first).getByLabelText('Passage 1')).toHaveTextContent('Intro line.')
    expect(within(first).getByLabelText('Passage 1').textContent).not.toContain('\n\n\n')
    fireEvent.click(within(first).getByRole('button', { name: 'Show text before' }))
    fireEvent.click(within(first).getByRole('button', { name: 'Show text after' }))
    expect(within(first).getByText('Before the match.')).toBeInTheDocument()
    expect(within(first).getByText('After the match.')).toBeInTheDocument()
    fireEvent.click(within(first).getByRole('button', { name: 'Show less' }))
    expect(within(first).getByLabelText('Passage 1')).not.toHaveTextContent('Intro line.')
  })
})
