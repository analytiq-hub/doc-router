import { MessageSquarePlus, Send, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'

import type { KbChatSource as ChatSource, KbCoverage, KbScope } from '@docrouter/sdk'

import { useKbTeamApi } from '@/api/kbQueries'
import { Markdown } from '@/components/Markdown'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'

interface Turn {
  role: 'user' | 'assistant'
  content: string
  sources?: ChatSource[]
  coverage?: KbCoverage
}

const KEEP = 40 // turns kept in the browser
const WORKING = 'Working...'
const key = (teamId: string, storageKey: string) => `kbChat:${teamId}:${storageKey}`

function load(storage: string): Turn[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(storage) ?? '[]')
    return Array.isArray(saved) ? (saved as Turn[]) : []
  } catch {
    return []
  }
}

/** Keep the conversation in this browser; a browser that refuses (private window, full) keeps nothing. */
function save(storage: string, turns: Turn[]) {
  try {
    localStorage.setItem(storage, JSON.stringify(turns.slice(-KEEP)))
  } catch {
    /* not kept */
  }
}

const isAbort = (e: unknown) => e instanceof Error && e.name === 'AbortError'

const pagesOf = (s: ChatSource) =>
  s.page_start === s.page_end ? `page ${s.page_start}` : `pages ${s.page_start} to ${s.page_end}`

/** The sources an answer cites (`[n]`); all of them when it cites none. */
const citedSources = (turn: Turn): ChatSource[] => {
  const all = turn.sources ?? []
  const cited = all.filter((s) => turn.content.includes(`[${s.n}]`))
  return cited.length ? cited : all
}

/** The answer's markdown with each `[n]` citation made a link to the passage's page. */
export function withCitations(teamId: string, content: string, sources: ChatSource[]): string {
  return content.replace(/\[(\d+)\](?!\()/g, (cited, n: string) => {
    const source = sources.find((s) => s.n === Number(n))
    if (!source) return cited
    const title = `${source.source}, ${pagesOf(source)}`.replaceAll('"', "'")
    return `[\\[${n}\\]](/teams/${teamId}/docs/${source.document_id}?page=${source.page_start} "${title}")`
  })
}

/** Chat over a scope (doc-router-delta's docs/design/knowledge-base.md 12): the model searches the scope and answers with
 * numbered sources. Nothing is stored by the server: the conversation is kept in this browser
 * (under `storageKey`) and sent back with each question. Either a scope or a knowledge base (which
 * brings its own scope, prompt and model). */
export function KnowledgeChat({
  teamId,
  scope,
  knowledgeBaseId,
  storageKey,
  disabled,
  toolbar,
}: {
  teamId: string
  scope?: KbScope | null
  knowledgeBaseId?: string
  storageKey: string
  /** Why chat is not available (no scope, a scope that is too large). */
  disabled?: string
  /** Where to put the New chat button (the host's tab strip); above the conversation without one. */
  toolbar?: HTMLElement | null
}) {
  const storage = key(teamId, storageKey)
  const api = useKbTeamApi(teamId)
  const [turns, setTurns] = useState<Turn[]>(() => load(storage))
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const abort = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)

  // Another scope is another conversation.
  useEffect(() => {
    setTurns(load(storage))
    setError('')
    setStatus('')
  }, [storage])
  useEffect(() => {
    if (!busy) save(storage, turns)
  }, [storage, turns, busy])
  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: 'nearest' })
  }, [turns, status])
  useEffect(() => () => abort.current?.abort(), [])

  const send = () => {
    const text = question.trim()
    if (!text || busy || disabled) return
    const history: Turn[] = [...turns, { role: 'user', content: text }]
    setTurns([...history, { role: 'assistant', content: '' }])
    setQuestion('')
    setError('')
    setBusy(true)
    setStatus(WORKING) // until the answer starts: a search, then the text
    const controller = new AbortController()
    abort.current = controller
    const messages = history.map(({ role, content }) => ({ role, content }))
    const last = (change: (turn: Turn) => Turn) =>
      setTurns((current) => current.map((turn, i) => (i === current.length - 1 ? change(turn) : turn)))
    const failed = (e: unknown) => {
      if (!isAbort(e)) setError(e instanceof Error ? e.message : String(e))
    }
    void api
      .chatKnowledgeStream(
        { messages, stream: true, ...(scope ? { scope } : {}) },
        (event) => {
          if (event.error) {
            setError(event.error)
          } else if (event.chunk) {
            setStatus('')
            last((turn) => ({ ...turn, content: turn.content + event.chunk }))
          } else if (event.type === 'tool_call') {
            // What the model said before it searched ("I'll look...") is not the answer.
            last((turn) => ({ ...turn, content: '' }))
            setStatus(`Searching for “${event.arguments?.query ?? ''}”...`)
          } else if (event.type === 'tool_result') {
            setStatus(`Reading ${event.passages ?? 0} passages...`)
          } else if (event.done) {
            last((turn) => ({
              ...turn,
              sources: (event.sources as ChatSource[] | undefined) ?? [],
              coverage: event.coverage,
            }))
          }
        },
        failed,
        controller.signal,
        knowledgeBaseId,
      )
      .catch(failed)
      .finally(() => {
        setBusy(false)
        setStatus('')
        // An answer that never came is not kept.
        setTurns((current) =>
          current.length && current[current.length - 1].role === 'assistant' && !current[current.length - 1].content
            ? current.slice(0, -1)
            : current,
        )
      })
  }

  const unsearchable = (c?: KbCoverage) =>
    c && c.documents.total > c.documents.indexed + c.documents.skipped
      ? `${(c.documents.indexed + c.documents.skipped).toLocaleString()} of ${c.documents.total.toLocaleString()} documents were searchable.`
      : ''

  // The answer being prepared has no text yet: the status line stands in for it (an empty card
  // would look like a failure).
  const waiting = busy && turns.length > 0 && turns[turns.length - 1].role === 'assistant' && !turns[turns.length - 1].content
  const shown = waiting ? turns.slice(0, -1) : turns

  const newChat = (
    <Button type="button" variant="outline" size="sm" disabled={busy} onClick={() => setTurns([])}>
      <MessageSquarePlus data-icon="inline-start" />
      New chat
    </Button>
  )

  return (
    <div className="flex max-w-3xl flex-col gap-6">
      {shown.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Ask a question about these documents. The answer cites its sources, and the conversation stays in this browser.
        </p>
      ) : (
        <>
          {toolbar ? createPortal(newChat, toolbar) : <div className="flex justify-end">{newChat}</div>}
        <ol className="flex flex-col gap-6" aria-label="Conversation">
          {shown.map((turn, index) => (
            <li
              key={index}
              className={cn(
                'relative text-sm leading-relaxed', // `relative`: anchors the sr-only label, or it lengthens the window's scroll
                turn.role === 'user' ? 'ml-auto max-w-[80%] rounded-2xl bg-primary-soft px-4 py-2.5' : 'w-full px-1',
              )}
              data-role={turn.role}
            >
              <p className="sr-only">{turn.role === 'user' ? 'You' : 'Answer'}</p>
              <Markdown>{withCitations(teamId, turn.content, turn.sources ?? [])}</Markdown>
              {turn.sources?.length ? (
                <ol className="mt-4 flex flex-col gap-1 text-xs text-muted-foreground" aria-label="Sources">
                  {citedSources(turn).map((s) => (
                    <li key={s.n}>
                      [{s.n}]{' '}
                      <Link
                        to={`/teams/${teamId}/docs/${s.document_id}?page=${s.page_start}`}
                        className="text-primary underline-offset-2 hover:underline"
                      >
                        {s.source}
                      </Link>
                      , {pagesOf(s)}
                    </li>
                  ))}
                </ol>
              ) : null}
              {unsearchable(turn.coverage) ? (
                <p className="mt-2 text-xs text-muted-foreground">{unsearchable(turn.coverage)}</p>
              ) : null}
            </li>
          ))}
        </ol>
        </>
      )}
      {status ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Spinner className="size-4" />
          {status}
        </p>
      ) : null}
      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
      {disabled ? <p className="text-sm text-muted-foreground">{disabled}</p> : null}
      <form
        className="relative rounded-2xl border bg-card shadow-xs focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/50"
        onSubmit={(event) => {
          event.preventDefault()
          send()
        }}
      >
        <Textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              send()
            }
          }}
          placeholder="Ask a question about these documents"
          aria-label="Your question"
          className="max-h-48 min-h-12 resize-none rounded-2xl border-0 bg-transparent py-3 pr-14 pl-4 shadow-none focus-visible:ring-0"
          rows={1}
          disabled={Boolean(disabled)}
        />
        {busy ? (
          <Button
            type="button"
            variant="outline"
            size="icon"
            className="absolute right-2 bottom-2 rounded-full"
            aria-label="Stop"
            onClick={() => abort.current?.abort()}
          >
            <Square />
          </Button>
        ) : (
          <Button
            type="submit"
            size="icon"
            className="absolute right-2 bottom-2 rounded-full"
            aria-label="Send"
            disabled={!question.trim() || Boolean(disabled)}
          >
            <Send />
          </Button>
        )}
      </form>
    </div>
  )
}
