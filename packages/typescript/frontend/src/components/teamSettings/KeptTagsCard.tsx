import { Plus, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { toast } from 'sonner'

import type { KbKeptTagPreview as KeptTagPreview, KbKeptTagsSaved as KeptTagsSaved, Team } from '@docrouter/sdk'

import { useKeptTags, usePreviewKeptTag, useSaveKeptTags } from '@/api/kbQueries'
import { useTeamAllTags } from '@/api/teamQueries'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ErrorAlert } from '@/components/ErrorAlert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'

interface Row {
  tagId: string
  limit: string // pages; empty: the team's default
}

const n = (value: number) => value.toLocaleString()
const plural = (count: number, one: string, many = `${one}s`) => `${n(count)} ${count === 1 ? one : many}`

/** What keeping a tag with a limit would do, in a line. */
function previewText(p: KeptTagPreview): string {
  const waiting = p.waiting_documents
    ? `; ${plural(p.waiting_documents, 'document')} (${plural(p.waiting_pages, 'page')}) would wait`
    : ''
  const reading = p.ocr_pages ? ` ${plural(p.ocr_pages, 'page')} would be read with OCR.` : ''
  return `Would keep ${n(p.pinned_documents)} of ${plural(p.documents, 'document')} (${plural(p.pinned_pages, 'page')})${waiting}.${reading}`
}

/** The tags whose documents stay indexed (doc-router-delta's docs/design/knowledge-base.md 3, "Kept tags"): each with a
 * page limit. The earliest tagged documents that fit are kept searchable; the others wait. Saving
 * asks first when it starts more OCR than the team allows without asking. */
export function KeptTagsCard({ team }: { team: Team }) {
  const summary = useKeptTags(team.id)
  const tags = useTeamAllTags(team.id)
  const save = useSaveKeptTags(team.id)
  const preview = usePreviewKeptTag(team.id)
  const [rows, setRows] = useState<Row[] | null>(null)
  const [previews, setPreviews] = useState<Record<string, KeptTagPreview>>({})
  const [asking, setAsking] = useState<Extract<KeptTagsSaved, { status: 'confirmation_required' }> | null>(null)

  // The saved list, once loaded (and again after a save).
  useEffect(() => {
    if (!summary.data || rows !== null) return
    const own = new Map((team.kb_config.kept_tags ?? []).map((k) => [k.tag_id, k.page_limit]))
    setRows(summary.data.tags.map((t) => ({ tagId: t.tag_id, limit: own.get(t.tag_id) ? String(own.get(t.tag_id)) : '' })))
  }, [summary.data, rows, team.kb_config.kept_tags])

  const tagList = tags.data ?? []
  const nameOf = (id: string) => tagList.find((t) => t.id === id)?.name ?? 'A deleted tag'
  const usage = new Map((summary.data?.tags ?? []).map((t) => [t.tag_id, t]))
  const chosen = new Set((rows ?? []).map((r) => r.tagId))
  const free = tagList.filter((t) => !chosen.has(t.id))
  const defaultLimit = team.kb_config.kept_tag_page_limit

  const body = (confirm: boolean) => ({
    kept_tags: (rows ?? []).map((r) => ({ tag_id: r.tagId, page_limit: r.limit.trim() ? Number(r.limit) : null })),
    confirm,
  })
  const submit = (confirm: boolean) =>
    save.mutate(body(confirm), {
      onSuccess: (result) => {
        if (result.status === 'confirmation_required') {
          setAsking(result)
          return
        }
        setAsking(null)
        setRows(null)
        setPreviews({})
        toast.success('Kept tags saved')
      },
    })
  const setRow = (index: number, change: Partial<Row>) => {
    setRows((current) => (current ?? []).map((row, i) => (i === index ? { ...row, ...change } : row)))
    setPreviews({})
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Kept indexed</CardTitle>
        <CardDescription>
          Documents with these tags are searchable at once. The earliest tagged documents that fit a tag&apos;s page limit are kept;
          the others wait. Anything else is read when a search needs it.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault()
            submit(false)
          }}
        >
          {rows === null ? (
            <Skeleton className="h-16 w-full" />
          ) : rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">No tags are kept. Documents are read when a search covers them.</p>
          ) : (
            <ul className="flex flex-col gap-3">
              {rows.map((row, index) => {
                const used = usage.get(row.tagId)
                const shown = previews[row.tagId]
                return (
                  <li key={row.tagId} className="flex flex-col gap-1.5 rounded-lg border p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="min-w-32 font-medium">{nameOf(row.tagId)}</span>
                      <Input
                        type="number"
                        min={1}
                        className="w-40"
                        placeholder={`${n(defaultLimit)} pages`}
                        aria-label={`Page limit for ${nameOf(row.tagId)}`}
                        value={row.limit}
                        onChange={(e) => setRow(index, { limit: e.target.value })}
                      />
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={preview.isPending}
                        onClick={() =>
                          preview.mutate(
                            { tag_id: row.tagId, page_limit: row.limit.trim() ? Number(row.limit) : null },
                            { onSuccess: (result) => setPreviews((current) => ({ ...current, [row.tagId]: result })) },
                          )
                        }
                      >
                        Preview
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        className="ml-auto"
                        aria-label={`Stop keeping ${nameOf(row.tagId)}`}
                        onClick={() => setRows((current) => (current ?? []).filter((_, i) => i !== index))}
                      >
                        <X />
                      </Button>
                    </div>
                    {shown ? (
                      <p className="text-sm">{previewText(shown)}</p>
                    ) : used ? (
                      <p className="text-sm text-muted-foreground">
                        {n(used.pinned_pages)} of {plural(used.page_limit, 'page')} kept ({plural(used.pinned_documents, 'document')})
                        {used.waiting_documents ? `; ${plural(used.waiting_documents, 'document')} waiting` : ''}
                        {used.too_large_documents ? `; ${plural(used.too_large_documents, 'document')} too large for the limit` : ''}
                        {used.not_ready_documents ? `; ${plural(used.not_ready_documents, 'document')} still converting` : ''}.
                      </p>
                    ) : null}
                  </li>
                )
              })}
            </ul>
          )}
          {summary.data ? (
            <p className="text-sm text-muted-foreground">
              {n(summary.data.pinned_pages)} of {plural(summary.data.total_page_limit, 'page')} kept across all tags.
            </p>
          ) : null}
          <div className="flex items-center gap-2">
            {free.length > 0 && rows !== null ? (
              <Select
                value=""
                onValueChange={(value) => value && setRows((current) => [...(current ?? []), { tagId: value, limit: '' }])}
                items={free.map((t) => ({ value: t.id, label: t.name }))}
              >
                <SelectTrigger aria-label="Keep a tag" className="w-56">
                  <Plus className="size-4" />
                  <SelectValue placeholder="Keep a tag" />
                </SelectTrigger>
                <SelectContent>
                  {free.map((t) => (
                    <SelectItem key={t.id} value={t.id}>
                      {t.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            ) : null}
            <Button type="submit" disabled={save.isPending || rows === null}>
              Save
            </Button>
          </div>
          <ErrorAlert error={save.error ?? preview.error ?? summary.error} />
        </form>
      </CardContent>
      <ConfirmDialog
        open={asking !== null}
        title="Read the documents first?"
        message={
          asking
            ? `Keeping these tags reads ${plural(asking.ocr_pages, 'page')} with OCR, which costs money: more than the ${plural(asking.auto_ocr_pages, 'page')} this team allows without asking.`
            : ''
        }
        confirmLabel="Keep and read"
        destructive={false}
        busy={save.isPending}
        error={save.error}
        onConfirm={() => submit(true)}
        onClose={() => setAsking(null)}
      >
        {asking ? (
          <ul className="flex flex-col gap-1 text-sm">
            {asking.tags.map((p, i) => (
              <li key={i}>{previewText(p)}</li>
            ))}
          </ul>
        ) : null}
      </ConfirmDialog>
    </Card>
  )
}
