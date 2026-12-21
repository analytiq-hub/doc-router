import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import type { KbSearchResult } from '@docrouter/sdk'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { queryTerms, segments, snippet, squeezeBlankLines, termPattern } from '@/lib/passageText'

/** One match and the passages next to it. */
export type MatchGroup = { match: KbSearchResult; before: KbSearchResult[]; after: KbSearchResult[] }

/** The results as one group per match, best first: its neighbours (`neighbor_of` its rank) before
 * and after it in document order. */
export function groupResults(results: KbSearchResult[]): MatchGroup[] {
  const matches = results.filter((r) => r.is_matched)
  return matches
    .map((match, i) => {
      const rank = match.rank ?? i + 1
      const near = results.filter((r) => !r.is_matched && r.neighbor_of === rank)
      return {
        match,
        before: near.filter((r) => r.chunk_index < match.chunk_index),
        after: near.filter((r) => r.chunk_index > match.chunk_index),
      }
    })
    .sort((a, b) => (a.match.rank ?? 0) - (b.match.rank ?? 0))
}

const pagesOf = (r: KbSearchResult) =>
  r.page_start === r.page_end ? `Page ${r.page_start}` : `Pages ${r.page_start} to ${r.page_end}`

/** Why it was found: its words (the lexical search), its meaning (the semantic one), or both. */
function matchLabel(by: KbSearchResult['matched_by']): { label: string; title: string } {
  const words = by.includes('lexical')
  const meaning = by.includes('semantic')
  if (words && meaning) return { label: 'Words + meaning', title: 'Found by its words and by its meaning' }
  if (words) return { label: 'Words', title: 'Found by its words' }
  return { label: 'Meaning', title: 'Found by its meaning: it may not contain the words searched' }
}

function Marked({ text, pattern }: { text: string; pattern: RegExp | null }) {
  return (
    <>
      {segments(text, pattern).map((s, i) =>
        s.marked ? (
          <mark key={i} className="rounded-sm bg-yellow-200 px-0.5 text-foreground dark:bg-yellow-500/40">
            {s.text}
          </mark>
        ) : (
          s.text
        ),
      )}
    </>
  )
}

function Neighbours({ passages, pattern, side }: { passages: KbSearchResult[]; pattern: RegExp | null; side: 'before' | 'after' }) {
  return (
    <div className="flex flex-col gap-2" aria-label={side === 'before' ? 'Text before' : 'Text after'}>
      {passages.map((p) => (
        <div key={p.chunk_index} className="rounded-md border border-dashed bg-muted/40 p-2.5 text-muted-foreground">
          <p className="mb-1 text-xs">{pagesOf(p)}</p>
          <p className="break-words whitespace-pre-wrap">
            <Marked text={squeezeBlankLines(p.content)} pattern={pattern} />
          </p>
        </div>
      ))}
    </div>
  )
}

function MatchCard({
  teamId,
  group,
  pattern,
}: {
  teamId: string
  group: MatchGroup
  pattern: RegExp | null
}) {
  const { match, before, after } = group
  const [expanded, setExpanded] = useState(false)
  const [showBefore, setShowBefore] = useState(false)
  const [showAfter, setShowAfter] = useState(false)
  const whole = useMemo(() => squeezeBlankLines(match.content), [match.content])
  const glance = useMemo(() => snippet(whole, pattern), [whole, pattern])
  const open = expanded
  const cut = glance.before || glance.after
  const { label, title } = matchLabel(match.matched_by ?? [])
  return (
    <li className="rounded-lg border bg-card text-sm" data-rank={match.rank ?? undefined}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b bg-muted/50 px-3 py-2">
        <span className="font-semibold tabular-nums">#{match.rank}</span>
        <Badge variant={label === 'Meaning' ? 'outline' : 'info'} title={title}>
          {label}
        </Badge>
        <Link
          to={`/teams/${teamId}/docs/${match.document_id}?page=${match.page_start}`}
          className="font-medium text-primary underline-offset-4 hover:underline"
        >
          {match.source}
        </Link>
        <span className="text-xs text-muted-foreground">{pagesOf(match)}</span>
        {match.heading_path ? <span className="text-xs text-muted-foreground">{match.heading_path}</span> : null}
      </div>
      <div className="flex flex-col gap-2 p-3">
        {showBefore && before.length ? <Neighbours passages={before} pattern={pattern} side="before" /> : null}
        <p className="break-words whitespace-pre-wrap" aria-label={`Passage ${match.rank}`}>
          {!open && glance.before ? <span className="text-muted-foreground">…{'\n'}</span> : null}
          <Marked text={open ? whole : glance.text} pattern={pattern} />
          {!open && glance.after ? <span className="text-muted-foreground">{'\n'}…</span> : null}
        </p>
        {showAfter && after.length ? <Neighbours passages={after} pattern={pattern} side="after" /> : null}
        {cut || before.length || after.length ? (
          <div className="flex flex-wrap gap-x-3 gap-y-1">
            {cut ? (
              <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setExpanded(!expanded)}>
                {expanded ? 'Show less' : 'Show whole passage'}
              </Button>
            ) : null}
            {before.length ? (
              <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setShowBefore(!showBefore)}>
                {showBefore ? 'Hide text before' : 'Show text before'}
              </Button>
            ) : null}
            {after.length ? (
              <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setShowAfter(!showAfter)}>
                {showAfter ? 'Hide text after' : 'Show text after'}
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  )
}

/** The passages found, one card per match, best first: its rank, why it was found (words, meaning
 * or both), the document and pages, and the lines around the first word searched, marked. A card
 * opens to its whole passage, and to the passages before and after it.
 * Blank lines are squeezed for reading; the stored passage is unchanged. */
export function KnowledgeSearchResults({
  teamId,
  query,
  results,
}: {
  teamId: string
  query: string
  results: KbSearchResult[]
}) {
  const pattern = useMemo(() => termPattern(queryTerms(query)), [query])
  const groups = useMemo(() => groupResults(results), [results])
  const n = groups.length
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">
        {n.toLocaleString()} {n === 1 ? 'match' : 'matches'} for “{query}”.
      </p>
      <ul className="flex max-w-3xl flex-col gap-3" aria-label="Search results">
        {groups.map((group) => (
          <MatchCard
            key={`${group.match.document_id}:${group.match.chunk_index}`}
            teamId={teamId}
            group={group}
            pattern={pattern}
          />
        ))}
      </ul>
    </div>
  )
}

