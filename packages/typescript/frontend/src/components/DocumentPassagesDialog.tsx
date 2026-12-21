import { Link } from 'react-router-dom'

import { useDocumentPassages } from '@/api/kbQueries'
import { ErrorAlert } from '@/components/ErrorAlert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'

const pagesOf = (start: number, end: number) => (start === end ? `Page ${start}` : `Pages ${start} to ${end}`)

/** A document's passages as the search index holds them, in order: what a search can find, and how
 * the chunking settings cut the document. Each passage links to its page. */
export function DocumentPassagesDialog({
  teamId,
  documentId,
  documentName,
  onClose,
}: {
  teamId: string
  documentId: string
  documentName?: string
  onClose: () => void
}) {
  const found = useDocumentPassages(teamId, documentId)
  const pages = found.data?.pages ?? []
  const passages = pages.flatMap((page) => page.passages)
  const total = pages[0]?.total_count ?? 0
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Passages{documentName ? `: ${documentName}` : ''}</DialogTitle>
          <DialogDescription>
            {found.isPending
              ? 'Loading...'
              : total === 0
                ? 'This document has no passages: it is not searchable yet.'
                : `${total.toLocaleString()} ${total === 1 ? 'passage' : 'passages'}, as the search index holds them.`}
          </DialogDescription>
        </DialogHeader>
        <ErrorAlert error={found.error} />
        <div className="max-h-[65vh] overflow-y-auto pr-1">
          {found.isPending ? (
            <div className="flex flex-col gap-2">
              <Skeleton className="h-20 w-full" />
              <Skeleton className="h-20 w-full" />
            </div>
          ) : (
            <ol className="flex flex-col gap-2" aria-label="Passages">
              {passages.map((p) => (
                <li key={p.chunk_index} className="rounded-lg border bg-card text-sm">
                  {/* Sticks to the top of the list while its passage is in view: a passage can be
                      far taller than the dialog, and this says which one is being read. */}
                  <div
                    className="sticky -top-px z-10 flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5 rounded-t-lg border-b bg-muted px-3 py-1.5 text-xs text-muted-foreground"
                    aria-label={`Passage ${p.chunk_index + 1} of ${total}`}
                  >
                    <span className="font-medium text-foreground">
                      Passage {(p.chunk_index + 1).toLocaleString()} of {total.toLocaleString()}
                    </span>
                    <span aria-hidden>·</span>
                    <Link
                      to={`/teams/${teamId}/docs/${documentId}?page=${p.page_start}`}
                      className="text-primary underline-offset-4 hover:underline"
                    >
                      {pagesOf(p.page_start, p.page_end)}
                    </Link>
                    {p.heading_path ? (
                      <>
                        <span aria-hidden>·</span>
                        <span>{p.heading_path}</span>
                      </>
                    ) : null}
                    {p.chunk_type !== 'prose' ? (
                      <>
                        <span aria-hidden>·</span>
                        <span>{p.chunk_type}</span>
                      </>
                    ) : null}
                    <span aria-hidden>·</span>
                    <span>{p.token_count.toLocaleString()} tokens</span>
                  </div>
                  <p className="whitespace-pre-wrap break-words p-3">{p.content}</p>
                </li>
              ))}
            </ol>
          )}
          {found.hasNextPage ? (
            <div className="mt-3 flex justify-center">
              <Button variant="outline" size="sm" disabled={found.isFetchingNextPage} onClick={() => void found.fetchNextPage()}>
                {found.isFetchingNextPage ? 'Loading...' : `Show more (${passages.length.toLocaleString()} of ${total.toLocaleString()})`}
              </Button>
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}
