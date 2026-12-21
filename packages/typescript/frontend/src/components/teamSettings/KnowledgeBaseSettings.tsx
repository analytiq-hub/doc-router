import { useState } from 'react'
import { toast } from 'sonner'

import type { KbChunkerType, KbChunkingPreset, KbConfig, Team } from '@docrouter/sdk'

import { useKbChatModels, useTestEmbedding, useUpdateKbConfig } from '@/api/kbQueries'
import { ErrorAlert } from '@/components/ErrorAlert'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { useAppSession } from '@/contexts/AppSessionContext'
import { isSysAdmin } from '@/utils/roles'

const PRESET_LABELS: Record<KbChunkingPreset, string> = {
  standard: 'Standard',
  short: 'Short passages',
  long: 'Long sections',
  custom: 'Custom',
}

const CHUNKER_LABELS: Record<KbChunkerType, string> = {
  recursive: 'Recursive: keeps headings and tables together',
  token: 'Tokens',
  word: 'Words',
  sentence: 'Sentences',
}

const LIMIT_FIELDS: {
  name: 'scope_page_limit' | 'auto_ocr_pages' | 'eviction_days' | 'kept_tag_page_limit' | 'kept_total_page_limit'
  label: string
  help: string
  min: number
}[] = [
  { name: 'scope_page_limit', label: 'Pages one search covers', help: 'A larger scope must be narrowed.', min: 1 },
  {
    name: 'auto_ocr_pages',
    label: 'Pages read without asking',
    help: 'More OCR than this asks before it runs. 0 always asks.',
    min: 0,
  },
  { name: 'eviction_days', label: 'Days before unused passages go', help: 'Kept tags are never removed.', min: 1 },
  { name: 'kept_tag_page_limit', label: 'Pages per kept tag', help: 'The limit a newly kept tag starts with.', min: 1 },
  { name: 'kept_total_page_limit', label: 'Pages kept in total', help: 'Across all kept tags.', min: 1 },
]

const TEST_SENTENCE = 'Water damage in the kitchen after the pipe burst'
const DEFAULT_CHAT_MODEL = '__default__'

/** The team's knowledge base settings (doc-router-delta's docs/design/knowledge-base.md 3 and 6):
 * the embedding model, how documents are cut into passages, the page limits, and the chat model. */
export function KnowledgeBaseSettingsForm({ team }: { team: Team }) {
  const config: KbConfig = team.kb_config
  const catalog = team.kb_catalog
  const { session } = useAppSession()
  const update = useUpdateKbConfig(team.id)
  const test = useTestEmbedding()
  const chatModels = useKbChatModels(team.id)

  const [model, setModel] = useState(config.embedding_model)
  const [chatModel, setChatModel] = useState(config.chat_model ?? DEFAULT_CHAT_MODEL)
  const [preset, setPreset] = useState<KbChunkingPreset>(config.chunking.preset)
  const [chunker, setChunker] = useState<KbChunkerType>(config.chunking.chunker_type)
  const [size, setSize] = useState(String(config.chunking.chunk_size))
  const [overlap, setOverlap] = useState(String(config.chunking.chunk_overlap))
  const [stripNumbers, setStripNumbers] = useState(config.chunking.preprocess.strip_page_numbers)
  const [stripBreaks, setStripBreaks] = useState(config.chunking.preprocess.strip_page_breaks)
  const [prependHeading, setPrependHeading] = useState(config.chunking.preprocess.prepend_heading_path)
  const [patterns, setPatterns] = useState(config.chunking.preprocess.strip_patterns.join('\n'))
  const [advanced, setAdvanced] = useState(false)
  // The limits count pages, not documents (doc-router-delta's docs/design/knowledge-base.md 2).
  const [limits, setLimits] = useState({
    scope_page_limit: String(config.scope_page_limit),
    auto_ocr_pages: String(config.auto_ocr_pages),
    eviction_days: String(config.eviction_days),
    kept_tag_page_limit: String(config.kept_tag_page_limit),
    kept_total_page_limit: String(config.kept_total_page_limit),
  })

  const models = catalog.embedding_models
  const chosen = models.find((m) => m.id === model)
  const presetInfo = catalog.chunking_presets.find((p) => p.name === preset)
  const canTest = isSysAdmin(session)
  const chatOptions = [
    { value: DEFAULT_CHAT_MODEL, label: 'The team’s default' },
    ...(chatModels.data?.models ?? []).map((m) => ({ value: m, label: m })),
    // A model saved before and no longer enabled stays shown, so it is not dropped silently.
    ...(config.chat_model && chatModels.data && !chatModels.data.models.includes(config.chat_model)
      ? [{ value: config.chat_model, label: `${config.chat_model} (not enabled)` }]
      : []),
  ]

  const save = () =>
    update.mutate(
      {
        embedding_model: model,
        chat_model: chatModel === DEFAULT_CHAT_MODEL ? null : chatModel,
        scope_page_limit: Number(limits.scope_page_limit),
        auto_ocr_pages: Number(limits.auto_ocr_pages),
        eviction_days: Number(limits.eviction_days),
        kept_tag_page_limit: Number(limits.kept_tag_page_limit),
        kept_total_page_limit: Number(limits.kept_total_page_limit),
        chunking: {
          preset,
          chunker_type: chunker,
          chunk_size: Number(size),
          chunk_overlap: Number(overlap),
          preprocess: {
            strip_page_numbers: stripNumbers,
            strip_page_breaks: stripBreaks,
            prepend_heading_path: prependHeading,
            heading_split_depth: config.chunking.preprocess.heading_split_depth,
            strip_patterns: patterns
              .split('\n')
              .map((line) => line.trim())
              .filter(Boolean),
          },
        },
      },
      { onSuccess: () => toast.success('Knowledge base settings saved') },
    )

  return (
    <Card>
      <CardHeader>
        <CardDescription>
          How documents are searched by meaning and by words. A document is indexed once, and a search chooses which
          documents it covers. Changing the model or the passage size re-indexes in the background.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            save()
          }}
        >
          <FieldGroup>
            <Field>
              <FieldLabel htmlFor="kb-model">Embedding model</FieldLabel>
              <div className="flex items-center gap-2">
                <Select
                  value={model}
                  onValueChange={(value) => {
                    if (!value) return
                    setModel(value)
                    test.reset()
                  }}
                  items={models.map((m) => ({ value: m.id, label: m.name }))}
                >
                  <SelectTrigger id="kb-model" className="w-80">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {models.map((m) => (
                      <SelectItem key={m.id} value={m.id}>
                        {m.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {canTest ? (
                  <Button
                    type="button"
                    variant="outline"
                    disabled={test.isPending}
                    onClick={() => test.mutate({ model, input: TEST_SENTENCE })}
                  >
                    Test model
                  </Button>
                ) : null}
              </div>
              {chosen ? (
                <FieldDescription>
                  {chosen.description} {chosen.width} dimensions, about ${chosen.price_per_million_tokens.toFixed(2)} per
                  million tokens.
                </FieldDescription>
              ) : null}
              {test.data ? (
                <Alert>
                  <AlertDescription>
                    The model answers: {test.data.dimensions} dimensions.
                  </AlertDescription>
                </Alert>
              ) : null}
              <ErrorAlert error={test.error} />
            </Field>

            <Field>
              <FieldLabel htmlFor="kb-chunking">Passage size</FieldLabel>
              <Select
                value={preset}
                onValueChange={(value) => value && setPreset(value as KbChunkingPreset)}
                items={(['standard', 'short', 'long', 'custom'] as const).map((value) => ({
                  value,
                  label: PRESET_LABELS[value],
                }))}
              >
                <SelectTrigger id="kb-chunking" className="w-80">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(['standard', 'short', 'long', 'custom'] as const).map((value) => (
                    <SelectItem key={value} value={value}>
                      {PRESET_LABELS[value]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FieldDescription>
                {presetInfo
                  ? `${presetInfo.chunk_size} tokens per passage, ${presetInfo.chunk_overlap} repeated from the previous one. `
                  : 'Your own chunker, size and overlap. '}
                Smaller passages match more precisely but lose context; larger ones keep context but dilute the match.
                Overlap keeps a sentence cut at a boundary whole in one passage.
              </FieldDescription>
            </Field>

            {preset === 'custom' ? (
              <>
                <Field>
                  <FieldLabel htmlFor="kb-chunker">Chunker</FieldLabel>
                  <Select
                    value={chunker}
                    onValueChange={(value) => value && setChunker(value as KbChunkerType)}
                    items={catalog.chunker_types.map((value) => ({ value, label: CHUNKER_LABELS[value] }))}
                  >
                    <SelectTrigger id="kb-chunker" className="w-80">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {catalog.chunker_types.map((value) => (
                        <SelectItem key={value} value={value}>
                          {CHUNKER_LABELS[value]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>
                <div className="flex gap-4">
                  <Field className="w-40">
                    <FieldLabel htmlFor="kb-size">Tokens per passage</FieldLabel>
                    <Input
                      id="kb-size"
                      type="number"
                      min={catalog.min_chunk_size}
                      max={catalog.max_chunk_size}
                      value={size}
                      onChange={(e) => setSize(e.target.value)}
                    />
                  </Field>
                  <Field className="w-40">
                    <FieldLabel htmlFor="kb-overlap">Overlap in tokens</FieldLabel>
                    <Input
                      id="kb-overlap"
                      type="number"
                      min={0}
                      value={overlap}
                      onChange={(e) => setOverlap(e.target.value)}
                    />
                  </Field>
                </div>
              </>
            ) : null}

            <Field>
              <FieldLabel htmlFor="kb-chat-model">Chat model</FieldLabel>
              <Select value={chatModel} onValueChange={(value) => value && setChatModel(value)} items={chatOptions}>
                <SelectTrigger id="kb-chat-model" className="w-80">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {chatOptions.map((o) => (
                    <SelectItem key={o.value} value={o.value}>
                      {o.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FieldDescription>
                Answers questions about documents, unless a knowledge base names its own model.
              </FieldDescription>
            </Field>

            <div>
              <Button type="button" variant="ghost" aria-expanded={advanced} onClick={() => setAdvanced((v) => !v)}>
                {advanced ? 'Hide advanced settings' : 'Show advanced settings'}
              </Button>
            </div>
            {advanced ? (
              <div className="flex flex-col gap-3">
                <Label className="flex cursor-pointer items-center gap-2 font-normal">
                  <Checkbox checked={stripNumbers} onCheckedChange={(checked) => setStripNumbers(checked === true)} />
                  Remove page numbers
                </Label>
                <Label className="flex cursor-pointer items-center gap-2 font-normal">
                  <Checkbox checked={stripBreaks} onCheckedChange={(checked) => setStripBreaks(checked === true)} />
                  Remove page-break lines
                </Label>
                <Label className="flex cursor-pointer items-center gap-2 font-normal">
                  <Checkbox
                    checked={prependHeading}
                    onCheckedChange={(checked) => setPrependHeading(checked === true)}
                  />
                  Add the nearest heading to each passage when embedding
                </Label>
                <Field>
                  <FieldLabel htmlFor="kb-patterns">Text to remove</FieldLabel>
                  <Textarea
                    id="kb-patterns"
                    value={patterns}
                    onChange={(e) => setPatterns(e.target.value)}
                    placeholder="One regular expression per line"
                  />
                  <FieldDescription>For example, a confidentiality footer repeated on every page.</FieldDescription>
                </Field>
                <div className="grid max-w-xl grid-cols-2 gap-4">
                  {LIMIT_FIELDS.map((field) => (
                    <Field key={field.name}>
                      <FieldLabel htmlFor={`kb-${field.name}`}>{field.label}</FieldLabel>
                      <Input
                        id={`kb-${field.name}`}
                        type="number"
                        min={field.min}
                        value={limits[field.name]}
                        onChange={(e) => setLimits((current) => ({ ...current, [field.name]: e.target.value }))}
                      />
                      <FieldDescription>{field.help}</FieldDescription>
                    </Field>
                  ))}
                </div>
              </div>
            ) : null}

            <ErrorAlert error={update.error} />
            <div>
              <Button type="submit" disabled={update.isPending}>
                Save
              </Button>
            </div>
          </FieldGroup>
        </form>
      </CardContent>
    </Card>
  )
}
