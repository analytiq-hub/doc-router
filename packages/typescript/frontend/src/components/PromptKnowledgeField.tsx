import { useState } from 'react'

import type { PromptKnowledge } from '@docrouter/sdk'

import { useKnowledgeBases } from '@/api/kbQueries'
import { Checkbox } from '@/components/ui/checkbox'
import { Field, FieldDescription, FieldLabel, FieldLegend, FieldSet } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

const NONE = 'none'
const DEFAULT_TOP_K = 5
const DEFAULT_ROUNDS = 4

/** A whole number from a number box, kept as text while it is typed (so it can be cleared and
 * retyped); `commit` gets it once it is in range. */
function NumberBox({
  id,
  label,
  min,
  max,
  value,
  placeholder,
  disabled,
  commit,
}: {
  id: string
  label: string
  min: number
  max: number
  value: number | null | undefined
  placeholder?: string
  disabled: boolean
  commit: (n: number | null) => void
}) {
  const [typed, setTyped] = useState<string | null>(null)
  return (
    <Field className="w-44">
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input
        id={id}
        type="number"
        min={min}
        max={max}
        placeholder={placeholder}
        value={typed ?? value ?? ''}
        disabled={disabled}
        onChange={(e) => {
          setTyped(e.target.value)
          const n = Number(e.target.value)
          if (e.target.value === '') commit(null)
          else if (Number.isInteger(n) && n >= min && n <= max) commit(n)
        }}
        onBlur={() => setTyped(null)}
      />
    </Field>
  )
}

/** What the model may search while it reads a document, and in which knowledge base
 * (doc-router-delta's docs/design/knowledge-base.md 12). A prompt never carries filters of its own:
 * the knowledge base says which documents. A prompt may narrow them to the document's case.
 * (doc-router's prompts run on documents only; delta's case prompts are not ported.) */
export function PromptKnowledgeField({
  teamId,
  value,
  disabled,
  onChange,
}: {
  teamId: string
  value: PromptKnowledge | null | undefined
  disabled: boolean
  onChange: (value: PromptKnowledge | null) => void
}) {
  const knowledgeBases = useKnowledgeBases(teamId)
  const known = knowledgeBases.data?.knowledge_bases ?? []
  const chosen = value?.knowledge_base_id ?? null
  const items = [
    { value: NONE, label: 'None: the model reads only this document' },
    ...known.map((kb) => ({ value: kb.id, label: kb.name })),
    // A knowledge base deleted since the prompt was saved stays shown, so it is not dropped silently.
    ...(chosen && knowledgeBases.data && !known.some((kb) => kb.id === chosen)
      ? [{ value: chosen, label: '(a deleted knowledge base)' }]
      : []),
  ]
  // A prompt without a knowledge base has no search settings.
  const set = (update: Partial<PromptKnowledge>) =>
    onChange({ top_k: DEFAULT_TOP_K, ...value, knowledge_base_id: chosen, ...update })

  return (
    <FieldSet>
      <FieldLegend variant="label">Search a knowledge base</FieldLegend>
      <FieldDescription>
        Let the model look for passages in a knowledge base while it reads this document: policies, earlier claims,
        rules. The result lists what it used. Documents not indexed yet are prepared when the prompt runs.
      </FieldDescription>
      <Field className="max-w-md">
        <FieldLabel htmlFor="prompt-knowledge-base">Knowledge base</FieldLabel>
        <Select
          value={chosen ?? NONE}
          onValueChange={(id) => {
            if (!id) return
            if (id === NONE) onChange(null)
            else set({ knowledge_base_id: id })
          }}
          items={items}
          disabled={disabled}
        >
          <SelectTrigger id="prompt-knowledge-base">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {items.map((item) => (
              <SelectItem key={item.value} value={item.value}>
                {item.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {known.length === 0 && knowledgeBases.data ? (
          <FieldDescription>There are no knowledge bases yet: create one under Knowledge bases.</FieldDescription>
        ) : null}
      </Field>
      {chosen ? (
        <Label className="flex cursor-pointer items-center gap-2 font-normal">
          <Checkbox
            checked={value?.same_case === true}
            disabled={disabled}
            onCheckedChange={(checked) => set({ same_case: checked === true })}
          />
          Only documents in the same case as the one being read
        </Label>
      ) : null}
      {chosen ? (
        <div className="flex flex-wrap gap-4">
          <NumberBox
            id="prompt-knowledge-top-k"
            label="Passages per search"
            min={1}
            max={10}
            value={value?.top_k ?? DEFAULT_TOP_K}
            disabled={disabled}
            commit={(n) => set({ top_k: n ?? DEFAULT_TOP_K })}
          />
          <NumberBox
            id="prompt-knowledge-rounds"
            label="Searches at most"
            min={1}
            max={12}
            placeholder={String(DEFAULT_ROUNDS)}
            value={value?.max_rounds}
            disabled={disabled}
            commit={(n) => set({ max_rounds: n })}
          />
        </div>
      ) : null}
    </FieldSet>
  )
}
