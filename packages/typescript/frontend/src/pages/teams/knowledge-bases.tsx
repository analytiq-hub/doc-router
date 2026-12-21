import { Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { toast } from 'sonner'

import type { KnowledgeBase } from '@docrouter/sdk'

import { useDeleteKnowledgeBase, useKnowledgeBases } from '@/api/kbQueries'
import { TextLink } from '@/components/TextLink'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ErrorAlert } from '@/components/ErrorAlert'
import { KnowledgeBaseDialog } from '@/components/KnowledgeBaseDialog'
import { PageHeader } from '@/components/PageHeader'
import { TeamPageContainer } from '@/components/TeamPageContainer'
import { RowActionsMenu } from '@/components/RowActionsMenu'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useTeamCapability } from '@/hooks/useTeamPermissions'
import { shortName } from '@/lib/shortName'
import { CAP_CONFIG_WRITE } from '@/utils/teamCapabilities'

/** The team's knowledge bases: named, saved scopes to search or ask
 * (doc-router-delta's docs/design/knowledge-base.md 12). Anyone who reads documents can use one; builders and admins
 * make and change them. */
export default function KnowledgeBasesPage() {
  const { teamId = '' } = useParams()
  const canWrite = useTeamCapability(teamId, CAP_CONFIG_WRITE).hasCapability
  const list = useKnowledgeBases(teamId)
  const remove = useDeleteKnowledgeBase(teamId)
  const [editing, setEditing] = useState<KnowledgeBase | 'new' | null>(null)
  const [deleting, setDeleting] = useState<KnowledgeBase | null>(null)
  const rows = list.data?.knowledge_bases ?? []

  return (
    <TeamPageContainer>
      <PageHeader
        title="Knowledge bases"
        subtitle="Named sets of documents to search or ask about. A knowledge base copies nothing: it says which documents."
        actions={
          canWrite ? (
            <Button onClick={() => setEditing('new')}>
              <Plus data-icon="inline-start" />
              New knowledge base
            </Button>
          ) : null
        }
      />
      <ErrorAlert error={list.error} />
      {list.isPending ? (
        <Skeleton className="h-32 w-full max-w-4xl" />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No knowledge bases yet.{canWrite ? ' Create one, or save a search as one.' : ''}
        </p>
      ) : (
        <div className="max-w-4xl rounded-lg border bg-card">
          <Table aria-label="Knowledge bases">
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Description</TableHead>
                <TableHead className="text-right">Documents</TableHead>
                <TableHead className="text-right">Pages</TableHead>
                <TableHead className="w-12">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((kb) => (
                <TableRow key={kb.id}>
                  <TableCell>
                    <TextLink
                      to={`/teams/${teamId}/knowledge-bases/${kb.id}`}
                    >
                      {kb.name}
                    </TextLink>
                  </TableCell>
                  <TableCell className="max-w-sm truncate text-muted-foreground">{kb.description}</TableCell>
                  <TableCell className="text-right">{kb.document_count.toLocaleString()}</TableCell>
                  <TableCell className="text-right">{kb.page_count.toLocaleString()}</TableCell>
                  <TableCell>
                    <RowActionsMenu
                      label={kb.name}
                      actions={[
                        { label: 'Search or ask', to: `/teams/${teamId}/knowledge-bases/${kb.id}` },
                        canWrite && { label: 'Update', icon: Pencil, onSelect: () => setEditing(kb) },
                        canWrite && { label: 'Delete', icon: Trash2, destructive: true, onSelect: () => setDeleting(kb) },
                      ]}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {editing ? (
        <KnowledgeBaseDialog teamId={teamId} existing={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />
      ) : null}
      <ConfirmDialog
        open={deleting !== null}
        title="Delete knowledge base"
        message={`Delete "${shortName(deleting?.name)}"? The documents and their search index stay as they are.`}
        busy={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          deleting &&
          remove.mutate(deleting.id, {
            onSuccess: () => {
              toast.success('Knowledge base deleted')
              setDeleting(null)
            },
          })
        }
        onClose={() => {
          setDeleting(null)
          remove.reset()
        }}
      />
    </TeamPageContainer>
  )
}
