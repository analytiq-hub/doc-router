import { useState } from 'react'
import { toast } from 'sonner'

import type { KbScope, KnowledgeBase } from '@docrouter/sdk'

import { useKbChatModels, useSaveKnowledgeBase } from '@/api/kbQueries'
import { FormDialog } from '@/components/FormDialog'
import { buildScope, formFromScope, ScopeBuilder, withRest } from '@/components/ScopeBuilder'
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'

const DEFAULT_MODEL = '__default__'

/** Create a knowledge base (`existing` omitted, optionally from a scope being searched) or edit one:
 * a name, a description, a scope and chat defaults. A knowledge base is a saved scope: nothing is
 * copied, it names which documents a search or a chat covers. Parts of a scope the form cannot show
 * (documents, cases) are kept as they are. */
export function KnowledgeBaseDialog({
  teamId,
  existing,
  initialScope,
  onClose,
  onSaved,
}: {
  teamId: string
  existing?: KnowledgeBase
  initialScope?: KbScope | null
  onClose: () => void
  onSaved?: (saved: KnowledgeBase) => void
}) {
  const start = formFromScope(existing?.scope ?? initialScope ?? {})
  const [name, setName] = useState(existing?.name ?? '')
  const [description, setDescription] = useState(existing?.description ?? '')
  const [prompt, setPrompt] = useState(existing?.system_prompt ?? '')
  const [model, setModel] = useState(existing?.model ?? DEFAULT_MODEL)
  const [form, setForm] = useState(start.form)
  const [rest] = useState(start.rest)
  const models = useKbChatModels(teamId)
  const save = useSaveKnowledgeBase(teamId)
  const scope = withRest(buildScope({ ...form, caseId: null }), rest)
  const kept = [
    rest.doc_ids?.length ? `${rest.doc_ids.length} documents` : '',
    rest.case_ids?.length ? `${rest.case_ids.length} ${rest.case_ids.length === 1 ? 'case' : 'cases'}` : '',
  ].filter(Boolean)

  const options = [{ value: DEFAULT_MODEL, label: 'The team’s default' }, ...(models.data?.models ?? []).map((m) => ({ value: m, label: m }))]

  return (
    <FormDialog
      title={existing ? `Update ${existing.name}` : 'New knowledge base'}
      description="A knowledge base names which documents a search or a chat covers. Nothing is copied from them."
      submitLabel={existing ? 'Save' : 'Create knowledge base'}
      submitDisabled={!name.trim() || scope === null}
      busy={save.isPending}
      error={save.error}
      size="wide"
      onClose={onClose}
      onSubmit={() =>
        scope &&
        save.mutate(
          {
            existingId: existing?.id,
            name: name.trim(),
            description: description.trim(),
            system_prompt: prompt.trim() || null,
            scope,
            model: model === DEFAULT_MODEL ? null : model,
          },
          {
            onSuccess: (saved) => {
              toast.success(existing ? 'Knowledge base saved' : 'Knowledge base created')
              onSaved?.(saved)
              onClose()
            },
          },
        )
      }
    >
      <Field>
        <FieldLabel htmlFor="kb-name">Name</FieldLabel>
        <Input id="kb-name" value={name} onChange={(e) => setName(e.target.value)} required />
      </Field>
      <Field>
        <FieldLabel htmlFor="kb-description">Description</FieldLabel>
        <Textarea id="kb-description" value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <Field>
        <FieldLabel>Which documents</FieldLabel>
        {kept.length ? <FieldDescription>Also covers {kept.join(' and ')}, as saved.</FieldDescription> : null}
        <ScopeBuilder teamId={teamId} form={form} onChange={setForm} showCase={false} />
      </Field>
      <Field>
        <FieldLabel htmlFor="kb-prompt">Instructions for chat</FieldLabel>
        <Textarea
          id="kb-prompt"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="For example: Answer as a claims adjuster, in two sentences."
        />
        <FieldDescription>Added to the chat model&apos;s instructions when someone asks this knowledge base.</FieldDescription>
      </Field>
      <Field>
        <FieldLabel htmlFor="kb-model">Chat model</FieldLabel>
        <Select value={model} onValueChange={(value) => value && setModel(value)} items={options}>
          <SelectTrigger id="kb-model" className="w-96">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {options.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Field>
    </FormDialog>
  )
}
