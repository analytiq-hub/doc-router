import { describe, expect, it } from 'vitest'
import type { ReconcileKnowledgeBaseResponse } from '@docrouter/sdk'

import { reconcileSummary } from './kbReconcile'

const base: ReconcileKnowledgeBaseResponse = {
  kb_id: 'kb1', missing_documents: ['d1'], stale_documents: [], orphaned_vectors: 0, missing_embeddings: 0, dry_run: false,
}

describe('reconcileSummary', () => {
  it('reports restored search indexes', () => {
    expect(reconcileSummary({ ...base, search_indexes: 'created' })).toBe(
      'Search indexes restored. 1 missing, 0 stale, 0 orphaned vectors',
    )
  })
  it('reports missing indexes on a dry run and check errors', () => {
    expect(reconcileSummary({ ...base, search_indexes: 'missing' })).toMatch(/^Search indexes missing\./)
    expect(reconcileSummary({ ...base, search_indexes: 'error' })).toMatch(/^Search indexes could not be checked\./)
  })
  it('keeps the usual message when indexes are fine or absent from the response', () => {
    expect(reconcileSummary({ ...base, search_indexes: 'ok' })).toBe('Reconciliation complete: 1 missing, 0 stale, 0 orphaned vectors')
    expect(reconcileSummary(base)).toBe('Reconciliation complete: 1 missing, 0 stale, 0 orphaned vectors')
  })
})
