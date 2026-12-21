import { Plus, X } from 'lucide-react'

import type { KbRange, KbScope } from '@docrouter/sdk'

import { CasePicker, type CaseChoice } from '@/components/CasePicker'
import { TagPicker } from '@/components/TagPicker'
import { Button } from '@/components/ui/button'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

export type Operator = 'is' | 'gte' | 'lte'
export interface MetadataRow {
  key: string
  operator: Operator
  value: string
}

/** What the scope form holds: the parts of a scope a person edits. */
export interface ScopeForm {
  tagIds: string[]
  tagMatch: 'any' | 'all'
  caseChoice: CaseChoice | null
  rows: MetadataRow[]
  from: string
  to: string
}

export const emptyScopeForm: ScopeForm = { tagIds: [], tagMatch: 'any', caseChoice: null, rows: [], from: '', to: '' }

const OPERATORS: { value: Operator; label: string }[] = [
  { value: 'is', label: 'is' },
  { value: 'gte', label: 'is at least' },
  { value: 'lte', label: 'is at most' },
]

/** A bound is a number when it looks like one, so 1500 is more than 300 (as text it is not). */
const bound = (value: string): string | number => (/^-?\d+(\.\d+)?$/.test(value.trim()) ? Number(value) : value.trim())

/** The scope the form describes, or null when nothing is chosen yet. */
export function buildScope(form: {
  tagIds: string[]
  tagMatch: 'any' | 'all'
  caseId: string | null
  rows: MetadataRow[]
  from: string
  to: string
}): KbScope | null {
  const scope: KbScope = {}
  if (form.tagIds.length) {
    scope.tag_ids = form.tagIds
    scope.tag_match = form.tagMatch
  }
  if (form.caseId) scope.case_ids = [form.caseId]
  const metadata: Record<string, string | KbRange> = {}
  for (const row of form.rows) {
    const key = row.key.trim()
    if (!key || !row.value.trim()) continue
    metadata[key] =
      row.operator === 'is' ? row.value.trim() : { ...(metadata[key] as KbRange | undefined), [row.operator]: bound(row.value) }
  }
  const filter: NonNullable<KbScope['filter']> = {}
  if (Object.keys(metadata).length) filter.metadata = metadata
  if (form.from) filter.upload_date_from = `${form.from}T00:00:00Z`
  if (form.to) filter.upload_date_to = `${form.to}T23:59:59Z`
  if (Object.keys(filter).length) scope.filter = filter
  return Object.keys(scope).length ? scope : null
}

/** A saved scope as a form, and the parts the form cannot show (documents, cases, the case's
 * metadata, a range with a strict bound): kept as they are, and put back by
 * ``withRest`` when it is saved. */
export function formFromScope(scope: KbScope): { form: ScopeForm; rest: KbScope } {
  const rest: KbScope = {}
  if (scope.doc_ids?.length) rest.doc_ids = scope.doc_ids
  if (scope.case_ids?.length) rest.case_ids = scope.case_ids
  const filter: NonNullable<KbScope['filter']> = {}
  if (scope.filter?.case_metadata) filter.case_metadata = scope.filter.case_metadata
  const rows: MetadataRow[] = []
  const strict: Record<string, string | KbRange> = {}
  for (const [key, value] of Object.entries(scope.filter?.metadata ?? {})) {
    if (typeof value === 'string') rows.push({ key, operator: 'is', value })
    else if (value.gt !== undefined || value.lt !== undefined) strict[key] = value
    else {
      if (value.gte !== undefined) rows.push({ key, operator: 'gte', value: String(value.gte) })
      if (value.lte !== undefined) rows.push({ key, operator: 'lte', value: String(value.lte) })
    }
  }
  if (Object.keys(strict).length) filter.metadata = strict
  if (Object.keys(filter).length) rest.filter = filter
  return {
    form: {
      tagIds: scope.tag_ids ?? [],
      tagMatch: scope.tag_match ?? 'any',
      caseChoice: null,
      rows,
      from: scope.filter?.upload_date_from?.slice(0, 10) ?? '',
      to: scope.filter?.upload_date_to?.slice(0, 10) ?? '',
    },
    rest,
  }
}

/** The scope with what the form could not show put back. */
export function withRest(built: KbScope | null, rest: KbScope): KbScope | null {
  const out: KbScope = { ...built, ...rest }
  const filter = { ...built?.filter, ...rest.filter }
  const metadata = { ...built?.filter?.metadata, ...rest.filter?.metadata }
  if (Object.keys(metadata).length) filter.metadata = metadata
  if (Object.keys(filter).length) out.filter = filter
  else delete out.filter
  return Object.keys(out).length ? out : null
}

/** The scope's fields: a case, tags (any or all), document fields (is, at least, at most), and
 * upload dates. Shared by the Search page and the knowledge base editor. */
export function ScopeBuilder({
  teamId,
  form,
  onChange,
  showCase = true,
}: {
  teamId: string
  form: ScopeForm
  onChange: (form: ScopeForm) => void
  showCase?: boolean
}) {
  const set = (change: Partial<ScopeForm>) => onChange({ ...form, ...change })
  const setRow = (index: number, change: Partial<MetadataRow>) =>
    set({ rows: form.rows.map((row, i) => (i === index ? { ...row, ...change } : row)) })

  return (
    <FieldGroup>
      {showCase ? (
        <Field>
          <FieldLabel htmlFor="scope-case">Case</FieldLabel>
          <CasePicker
            teamId={teamId}
            id="scope-case"
            value={form.caseChoice}
            onChange={(caseChoice) => set({ caseChoice })}
            placeholder="Any case"
            className="w-80"
          />
        </Field>
      ) : null}
      <Field>
        <FieldLabel>Tags</FieldLabel>
        <TagPicker teamId={teamId} value={form.tagIds} onChange={(tagIds) => set({ tagIds })} />
        {form.tagIds.length > 1 ? (
          <Select
            value={form.tagMatch}
            onValueChange={(value) => value && set({ tagMatch: value as 'any' | 'all' })}
            items={[
              { value: 'any', label: 'Documents with any of these tags' },
              { value: 'all', label: 'Documents with all of these tags' },
            ]}
          >
            <SelectTrigger aria-label="Match tags" className="w-80">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="any">Documents with any of these tags</SelectItem>
              <SelectItem value="all">Documents with all of these tags</SelectItem>
            </SelectContent>
          </Select>
        ) : null}
      </Field>
      <Field>
        <FieldLabel>Document fields</FieldLabel>
        <FieldDescription>
          For example, a policy number or a claim type: the document&apos;s metadata (its keys, such as policy_number).
        </FieldDescription>
        {form.rows.map((row, index) => (
          <div key={index} className="flex items-center gap-2">
            <Input
              className="w-48"
              placeholder="Field"
              aria-label={`Field ${index + 1}`}
              value={row.key}
              onChange={(e) => setRow(index, { key: e.target.value })}
            />
            <Select
              value={row.operator}
              onValueChange={(value) => value && setRow(index, { operator: value as Operator })}
              items={OPERATORS}
            >
              <SelectTrigger aria-label={`Comparison ${index + 1}`} className="w-36">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {OPERATORS.map((operator) => (
                  <SelectItem key={operator.value} value={operator.value}>
                    {operator.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Input
              className="w-48"
              placeholder="Value"
              aria-label={`Value ${index + 1}`}
              value={row.value}
              onChange={(e) => setRow(index, { value: e.target.value })}
            />
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={`Remove field ${index + 1}`}
              onClick={() => set({ rows: form.rows.filter((_, i) => i !== index) })}
            >
              <X />
            </Button>
          </div>
        ))}
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => set({ rows: [...form.rows, { key: '', operator: 'is', value: '' }] })}
          >
            <Plus data-icon="inline-start" />
            Add field
          </Button>
        </div>
      </Field>
      <div className="flex gap-4">
        <Field className="w-44">
          <FieldLabel htmlFor="scope-from">Uploaded from</FieldLabel>
          <Input id="scope-from" type="date" value={form.from} onChange={(e) => set({ from: e.target.value })} />
        </Field>
        <Field className="w-44">
          <FieldLabel htmlFor="scope-to">Uploaded to</FieldLabel>
          <Input id="scope-to" type="date" value={form.to} onChange={(e) => set({ to: e.target.value })} />
        </Field>
      </div>
    </FieldGroup>
  )
}
