import { describe, expect, it } from 'vitest'

import type { KbScope } from '@docrouter/sdk'

import { buildScope, emptyScopeForm, formFromScope, withRest } from './ScopeBuilder'

describe('buildScope', () => {
  it('is null when nothing is chosen', () => {
    expect(buildScope({ ...emptyScopeForm, caseId: null })).toBeNull()
  })

  it('builds tags, a case, metadata equality and ranges, and upload dates', () => {
    const scope = buildScope({
      tagIds: ['t1', 't2'],
      tagMatch: 'all',
      caseId: 'c1',
      rows: [
        { key: 'claim_type', operator: 'is', value: ' water ' },
        { key: 'amount', operator: 'gte', value: '300' },
        { key: 'amount', operator: 'lte', value: '1500' },
        { key: 'region', operator: 'gte', value: 'M' },
        { key: '', operator: 'is', value: 'ignored' },
        { key: 'blank', operator: 'is', value: '  ' },
      ],
      from: '2026-01-01',
      to: '2026-06-30',
    })
    expect(scope).toEqual({
      tag_ids: ['t1', 't2'],
      tag_match: 'all',
      case_ids: ['c1'],
      filter: {
        metadata: { claim_type: 'water', amount: { gte: 300, lte: 1500 }, region: { gte: 'M' } },
        upload_date_from: '2026-01-01T00:00:00Z',
        upload_date_to: '2026-06-30T23:59:59Z',
      },
    })
  })
})

describe('formFromScope', () => {
  it('round-trips what the form shows', () => {
    const scope: KbScope = {
      tag_ids: ['t1'],
      tag_match: 'any',
      filter: {
        metadata: { policy: 'P-1', amount: { gte: 10, lte: 20 } },
        upload_date_from: '2026-02-01T00:00:00Z',
        upload_date_to: '2026-02-28T23:59:59Z',
      },
    }
    const { form, rest } = formFromScope(scope)
    expect(rest).toEqual({})
    expect(form.tagIds).toEqual(['t1'])
    expect(form.rows).toEqual([
      { key: 'policy', operator: 'is', value: 'P-1' },
      { key: 'amount', operator: 'gte', value: '10' },
      { key: 'amount', operator: 'lte', value: '20' },
    ])
    expect(withRest(buildScope({ ...form, caseId: null }), rest)).toEqual(scope)
  })

  it('keeps what the form cannot show and puts it back', () => {
    const scope: KbScope = {
      tag_ids: ['t1'],
      tag_match: 'any',
      doc_ids: ['d1', 'd2'],
      case_ids: ['c1'],
      filter: {
        metadata: { policy: 'P-1', amount: { gt: 5 } },
        case_metadata: { state: 'MA' },
      },
    }
    const { form, rest } = formFromScope(scope)
    expect(rest).toEqual({
      doc_ids: ['d1', 'd2'],
      case_ids: ['c1'],
      filter: { metadata: { amount: { gt: 5 } }, case_metadata: { state: 'MA' } },
    })
    expect(form.rows).toEqual([{ key: 'policy', operator: 'is', value: 'P-1' }])
    expect(withRest(buildScope({ ...form, caseId: null }), rest)).toEqual(scope)
  })

  it('drops an emptied filter', () => {
    expect(withRest({ tag_ids: ['t1'], tag_match: 'any' }, {})).toEqual({ tag_ids: ['t1'], tag_match: 'any' })
    expect(withRest(null, {})).toBeNull()
  })
})
