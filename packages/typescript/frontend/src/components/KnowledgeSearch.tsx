import { Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import type { KbCoverage, KbScope, KbSearchResult } from '@docrouter/sdk'

import { useKbCoverage, useKbPrepare, useKbSearch } from '@/api/kbQueries'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ErrorAlert } from '@/components/ErrorAlert'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group'
import { Progress } from '@/components/ui/progress'
import { Spinner } from '@/components/ui/spinner'
import { cn } from '@/lib/utils'

const PAGE_SIZE = 10

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`

/** The scope's size against the limit: the pages a search may cover. */
export const overLimit = (coverage: KbCoverage | undefined) =>
  coverage !== undefined && coverage.pages.total > coverage.page_limit

/** What is searchable in the scope, and what is not yet: said beside every search, so a scope
 * that is only partly indexed is never presented as complete. */
function CoverageLine({ coverage }: { coverage: KbCoverage }) {
  const { documents: d, pages } = coverage
  if (d.total === 0) return <p className="text-sm text-muted-foreground">No documents match.</p>
  const searchable = d.indexed + d.skipped
  const rest = d.not_indexed + d.failed
  return (
    <div className="flex flex-col gap-1.5 text-sm">
      <p>
        {plural(searchable, 'document')} of {d.total.toLocaleString()} {searchable === 1 && d.total === 1 ? 'is' : 'are'}{' '}
        searchable ({plural(pages.total, 'page')} in the scope).
      </p>
      {d.indexing > 0 ? (
        <div className="flex flex-col gap-1.5">
          <p className="text-muted-foreground">
            Reading {plural(d.indexing, 'document')}. Results from the others are shown meanwhile.
          </p>
          <Progress className="w-64" value={searchable} max={d.total} aria-label="Documents searchable" />
        </div>
      ) : null}
      {d.failed > 0 ? (
        <p className="text-destructive">
          {plural(d.failed, 'document')} could not be read; preparing the scope again retries them.
        </p>
      ) : null}
      {d.not_ready > 0 ? (
        <p className="text-muted-foreground">
          {plural(d.not_ready, 'document')} {d.not_ready === 1 ? 'is' : 'are'} still being converted to PDF.
        </p>
      ) : null}
      {rest > 0 && d.indexing === 0 ? (
        <p className="text-muted-foreground">{plural(rest, 'document')} not searchable yet.</p>
      ) : null}
    </div>
  )
}

function Passage({ teamId, result }: { teamId: string; result: KbSearchResult }) {
  const pages =
    result.page_start === result.page_end ? `Page ${result.page_start}` : `Pages ${result.page_start} to ${result.page_end}`
  return (
    <li
      className={cn(
        'rounded-lg border bg-card p-3 text-sm',
        !result.is_matched && 'ml-4 border-dashed bg-muted/40 text-muted-foreground',
      )}
      data-matched={result.is_matched}
    >
      <div className="mb-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <Link
          to={`/teams/${teamId}/docs/${result.document_id}?page=${result.page_start}`}
          className="font-medium text-primary underline-offset-4 hover:underline"
        >
          {result.source}
        </Link>
        <span className="text-xs text-muted-foreground">{pages}</span>
        {result.heading_path ? <span className="text-xs text-muted-foreground">{result.heading_path}</span> : null}
        {!result.is_matched ? <span className="text-xs">Next to a match</span> : null}
      </div>
      <p className="line-clamp-6 whitespace-pre-wrap">{result.content}</p>
    </li>
  )
}

/** Search a scope (doc-router-delta's docs/design/knowledge-base.md 3 and 5): a query box, the scope's coverage with
 * Prepare, and the passages found with a link to their page. The scope is chosen by the caller (the
 * Search page's filters, or a case). Nothing is read until someone searches: then a scope that is not
 * indexed yet is prepared, at once when the OCR it needs is under the team's allowance, else
 * after the user confirms. Opening a page never starts OCR. */
export function KnowledgeSearch({
  teamId,
  scope,
  canPrepare,
}: {
  teamId: string
  scope: KbScope | null
  canPrepare: boolean
}) {
  const coverage = useKbCoverage(teamId, scope)
  const search = useKbSearch(teamId)
  const prepare = useKbPrepare(teamId)
  const [query, setQuery] = useState('')
  const [shown, setShown] = useState(PAGE_SIZE)
  const [asking, setAsking] = useState<KbCoverage | null>(null)
  const scopeKey = JSON.stringify(scope)
  const found = coverage.data

  // The scope changed: what was found is no longer its answer.
  useEffect(() => {
    search.reset()
    setShown(PAGE_SIZE)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scopeKey])

  const tooLarge = overLimit(found)
  const unread = found ? found.documents.not_indexed + found.documents.failed : 0
  const runSearch = (size: number) => {
    if (!scope || !query.trim()) return
    setShown(size)
    search.mutate({ query: query.trim(), scope, top_k: size })
  }
  // A search over documents that are not read yet reads them first: at once when the OCR is within
  // the team's allowance, else after asking. The answer comes from what is searchable now.
  const run = (size: number) => {
    if (found && canPrepare && !tooLarge && unread > 0 && found.documents.indexing === 0) {
      if (found.ocr.pages > found.auto_ocr_pages) {
        setAsking(found)
        return
      }
      prepare.mutate({ scope: scope as KbScope })
    }
    runSearch(size)
  }
  const unsearchable = found !== undefined && found.documents.indexed + found.documents.skipped === 0
  const results = search.data?.results ?? []
  const matches = results.filter((r) => r.is_matched).length

  return (
    <div className="flex flex-col gap-4">
      <form
        className="flex max-w-2xl gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          run(PAGE_SIZE)
        }}
      >
        <InputGroup>
          <InputGroupAddon>
            <Search />
          </InputGroupAddon>
          <InputGroupInput
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Ask a question or enter words, a policy or claim number"
            aria-label="Search the text of the documents"
          />
        </InputGroup>
        <Button type="submit" disabled={!scope || !query.trim() || tooLarge || search.isPending}>
          Search
        </Button>
      </form>

      {scope === null ? (
        <p className="text-sm text-muted-foreground">Choose what to search: tags, a case or a filter.</p>
      ) : coverage.isPending ? (
        <Spinner className="size-4" />
      ) : found ? (
        <div className="flex flex-col gap-3">
          {tooLarge ? (
            <Alert variant="destructive">
              <AlertDescription>
                This scope has {plural(found.pages.total, 'page')} in {plural(found.documents.total, 'document')}; narrow
                it to {plural(found.page_limit, 'page')} or fewer.
              </AlertDescription>
            </Alert>
          ) : (
            <CoverageLine coverage={found} />
          )}
          {!tooLarge && unread > 0 && found.documents.indexing === 0 ? (
            canPrepare ? (
              <div>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={prepare.isPending}
                  onClick={() =>
                    prepare.mutate(
                      { scope },
                      { onSuccess: (response) => response.status === 'confirmation_required' && setAsking(response.coverage) },
                    )
                  }
                >
                  Make the scope searchable
                </Button>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">Ask someone who can run OCR to prepare this scope.</p>
            )
          ) : null}
        </div>
      ) : null}
      <ErrorAlert error={coverage.error ?? prepare.error ?? search.error} />

      {search.data ? (
        results.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {unsearchable
              ? 'Nothing is searchable in this scope yet.'
              : 'No passages found. Try other words, or widen the scope.'}
          </p>
        ) : (
          <div className="flex flex-col gap-3">
            <p className="text-sm text-muted-foreground">
              {plural(matches, 'match', 'matches')} for “{search.data.query}”.
            </p>
            <ul className="flex max-w-3xl flex-col gap-2" aria-label="Search results">
              {results.map((result) => (
                <Passage key={`${result.document_id}:${result.chunk_index}`} teamId={teamId} result={result} />
              ))}
            </ul>
            {matches >= shown && shown < 20 ? (
              <div>
                <Button variant="outline" size="sm" disabled={search.isPending} onClick={() => run(Math.min(shown + PAGE_SIZE, 20))}>
                  Show more
                </Button>
              </div>
            ) : null}
          </div>
        )
      ) : null}

      <ConfirmDialog
        open={asking !== null}
        title="Read the documents first?"
        message={
          asking
            ? `${plural(asking.ocr.documents, 'document')} (${asking.ocr.uncounted_documents ? 'about ' : ''}${plural(asking.ocr.pages, 'page')}${asking.ocr.uncounted_documents ? `; ${plural(asking.ocr.uncounted_documents, 'document')} not counted yet` : ''}) have no text yet. Reading them with OCR costs money: more than the ${plural(asking.auto_ocr_pages, 'page')} this team allows without asking.`
            : ''
        }
        confirmLabel="Read and search"
        destructive={false}
        busy={prepare.isPending}
        error={prepare.error}
        onConfirm={() => {
          if (!scope) return
          prepare.mutate(
            { scope, confirm: true },
            {
              onSuccess: () => {
                setAsking(null)
                runSearch(shown)
              },
            },
          )
        }}
        onClose={() => setAsking(null)}
      />
    </div>
  )
}
