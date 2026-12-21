import { useState } from 'react'
import { Link } from 'react-router-dom'

import type { KbDocumentState, KbScopeDocument } from '@docrouter/sdk'

import { useKnowledgeBaseDocuments } from '@/api/kbQueries'
import { DocumentPassagesDialog } from '@/components/DocumentPassagesDialog'
import { ErrorAlert } from '@/components/ErrorAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

const PAGE = 50

export const STATE_LABELS: Record<KbDocumentState, string> = {
  indexed: 'Searchable',
  indexing: 'Indexing',
  failed: 'Failed',
  not_indexed: 'Not indexed',
  skipped: 'No text',
  not_ready: 'Converting',
}
const ORDER: KbDocumentState[] = ['indexed', 'indexing', 'failed', 'not_indexed', 'skipped', 'not_ready']

function StateBadge({ doc }: { doc: KbScopeDocument }) {
  const variant = doc.state === 'failed' ? 'destructive' : doc.state === 'indexed' ? 'default' : 'secondary'
  return <Badge variant={variant}>{STATE_LABELS[doc.state]}</Badge>
}

/** The documents a knowledge base's scope matches now, each with its index state, passages and last
 * error; a row's passages open in a dialog. Filter by state; paged. */
export function KnowledgeDocuments({ teamId, knowledgeBaseId }: { teamId: string; knowledgeBaseId: string }) {
  const [state, setState] = useState<KbDocumentState | null>(null)
  const [skip, setSkip] = useState(0)
  const [viewing, setViewing] = useState<KbScopeDocument | null>(null)
  const found = useKnowledgeBaseDocuments(teamId, knowledgeBaseId, state ? [state] : [], skip, PAGE)
  const data = found.data
  const all = data ? Object.values(data.counts).reduce((a, b) => a + b, 0) : 0
  const choose = (next: KbDocumentState | null) => {
    setState(next)
    setSkip(0)
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter by state">
        <Button size="sm" variant={state === null ? 'default' : 'outline'} onClick={() => choose(null)}>
          All ({all.toLocaleString()})
        </Button>
        {ORDER.filter((s) => (data?.counts[s] ?? 0) > 0 || s === state).map((s) => (
          <Button key={s} size="sm" variant={state === s ? 'default' : 'outline'} onClick={() => choose(s)}>
            {STATE_LABELS[s]} ({(data?.counts[s] ?? 0).toLocaleString()})
          </Button>
        ))}
      </div>
      <ErrorAlert error={found.error} />
      {found.isPending ? (
        <Skeleton className="h-40 w-full" />
      ) : data && data.documents.length === 0 ? (
        <p className="text-sm text-muted-foreground">No documents{state ? ' in this state' : ' match this knowledge base'}.</p>
      ) : data ? (
        <Table aria-label="Documents" className={cn(found.isFetching && 'opacity-70')}>
          <TableHeader>
            <TableRow>
              <TableHead>Document</TableHead>
              <TableHead className="text-right">Pages</TableHead>
              <TableHead>State</TableHead>
              <TableHead className="text-right">Passages</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.documents.map((doc) => (
              <TableRow key={doc.document_id}>
                <TableCell className="max-w-80">
                  <Link
                    to={`/teams/${teamId}/docs/${doc.document_id}`}
                    className="block truncate font-medium text-primary underline-offset-4 hover:underline"
                    title={doc.document_name}
                  >
                    {doc.document_name || doc.document_id}
                  </Link>
                  {doc.error ? <p className="truncate text-xs text-destructive" title={doc.error}>{doc.error}</p> : null}
                  {!doc.error && doc.status_detail ? <p className="truncate text-xs text-muted-foreground">{doc.status_detail}</p> : null}
                </TableCell>
                <TableCell className="text-right tabular-nums">{doc.page_count.toLocaleString()}</TableCell>
                <TableCell>
                  <StateBadge doc={doc} />
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {doc.chunk_count ? (
                    <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setViewing(doc)}>
                      {doc.chunk_count.toLocaleString()}
                    </Button>
                  ) : (
                    <span className="text-muted-foreground">-</span>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      ) : null}
      {data && data.total_count > PAGE ? (
        <div className="flex items-center justify-end gap-2 text-sm text-muted-foreground">
          <span>
            {(skip + 1).toLocaleString()} to {Math.min(skip + PAGE, data.total_count).toLocaleString()} of{' '}
            {data.total_count.toLocaleString()}
          </span>
          <Button variant="outline" size="sm" disabled={skip === 0} onClick={() => setSkip(Math.max(0, skip - PAGE))}>
            Previous
          </Button>
          <Button variant="outline" size="sm" disabled={skip + PAGE >= data.total_count} onClick={() => setSkip(skip + PAGE)}>
            Next
          </Button>
        </div>
      ) : null}
      {viewing ? (
        <DocumentPassagesDialog
          teamId={teamId}
          documentId={viewing.document_id}
          documentName={viewing.document_name}
          onClose={() => setViewing(null)}
        />
      ) : null}
    </div>
  )
}
