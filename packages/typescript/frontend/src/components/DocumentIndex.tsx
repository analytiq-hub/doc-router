import { useState } from 'react'
import { toast } from 'sonner'

import { useDocumentIndex, useIndexDocument } from '@/api/kbQueries'
import { DocumentPassagesDialog } from '@/components/DocumentPassagesDialog'
import { ErrorAlert } from '@/components/ErrorAlert'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { getApiErrorMsg } from '@/utils/api'

/** Whether the document's text can be searched, and Index (doc-router-delta's
 * docs/design/knowledge-base.md): the knowledge base's index of the document, in the document page's
 * Info tab. A
 * document is searched once it has passages; they are made when a search or a kept tag needs them,
 * or here. */
export function DocumentIndex({
  teamId,
  documentId,
  canRun,
  readable,
}: {
  teamId: string
  documentId: string
  canRun: boolean
  readable: boolean
}) {
  const index = useDocumentIndex(teamId, documentId)
  const queue = useIndexDocument(teamId)
  const [viewing, setViewing] = useState(false)
  const found = index.data
  const busy = found?.status === 'queued' || found?.status === 'running'
  const stale = found?.status === 'completed' && !found.current
  const hasPassages = (found?.chunk_count ?? 0) > 0 && found?.status !== 'evicted'

  let summary: string
  if (!found) summary = ''
  else if (found.status === 'completed')
    summary = `Searchable: ${found.chunk_count?.toLocaleString()} ${found.chunk_count === 1 ? 'passage' : 'passages'}${stale ? ', made with older settings or OCR' : ''}.`
  else if (found.status === 'skipped') summary = 'There is no text to search in this document.'
  else if (found.status === 'running') summary = 'Reading the document to make it searchable...'
  else if (found.status === 'queued') summary = found.status_detail ?? 'Waiting to be made searchable.'
  else if (found.status === 'failed') summary = 'It could not be made searchable.'
  else if (found.status === 'evicted') summary = 'Not searched for a while, so its passages were removed. Searching it again brings them back.'
  else summary = 'Not searchable yet. A search that covers it makes it searchable.'

  const label = found?.status === 'completed' && !stale ? 'Index again' : 'Make searchable'
  return (
    <section aria-label="Search index" className="flex flex-col gap-2 border-t pt-3">
      <h3 className="text-sm font-medium">Search</h3>
      {index.isPending ? (
        <Skeleton className="h-10 w-full" />
      ) : (
        <>
          <p className="text-sm text-muted-foreground">{summary}</p>
          {found?.error ? <p className="text-xs text-destructive">{found.error}</p> : null}
        </>
      )}
      <ErrorAlert error={index.error ?? queue.error} />
      {hasPassages || (canRun && readable) ? (
        <div className="flex flex-wrap gap-2">
          {hasPassages ? (
            <Button variant="outline" size="sm" onClick={() => setViewing(true)}>
              View passages
            </Button>
          ) : null}
          {canRun && readable ? (
            <Button
              variant="outline"
              size="sm"
              disabled={busy || queue.isPending}
              onClick={() =>
                queue.mutate(
                  { documentId, force: found?.status === 'completed' && !stale },
                  {
                    onSuccess: () => toast.success('Queued: the document is being made searchable'),
                    onError: (error) => toast.error(`Could not queue it: ${getApiErrorMsg(error)}`),
                  },
                )
              }
            >
              {label}
            </Button>
          ) : null}
        </div>
      ) : null}
      {viewing ? <DocumentPassagesDialog teamId={teamId} documentId={documentId} onClose={() => setViewing(false)} /> : null}
    </section>
  )
}
