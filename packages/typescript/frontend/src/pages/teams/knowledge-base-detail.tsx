import { Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'

import { useDeleteKnowledgeBase, useKnowledgeBase } from '@/api/kbQueries'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ErrorAlert } from '@/components/ErrorAlert'
import { KnowledgeBaseDialog } from '@/components/KnowledgeBaseDialog'
import { KnowledgeDocuments } from '@/components/KnowledgeDocuments'
import { PageHeader } from '@/components/PageHeader'
import { TeamPageContainer } from '@/components/TeamPageContainer'
import { ScopeTabs } from '@/components/ScopeTabs'
import { Button, buttonVariants } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { useTeamPermissions } from '@/hooks/useTeamPermissions'
import { shortName } from '@/lib/shortName'
import { CAP_CONFIG_WRITE, CAP_RUNS_EXECUTE } from '@/utils/teamCapabilities'

/** A 404 from the API (the SDK's error carries the status). */
const notFound = (error: unknown) =>
  typeof error === 'object' && error !== null && (error as { status?: number }).status === 404

/** One knowledge base: its documents with their index state and passages (Documents, first), and
 * search them or ask about them. A chat uses the knowledge base's
 * own instructions and model; the conversation stays in this browser. */
export default function KnowledgeBaseDetailPage() {
  const { teamId = '', kbId: knowledgeBaseId = '' } = useParams()
  const navigate = useNavigate()
  const permissions = useTeamPermissions(teamId)
  const canWrite = permissions.hasCapability(CAP_CONFIG_WRITE)
  const canRun = permissions.hasCapability(CAP_RUNS_EXECUTE)
  const found = useKnowledgeBase(teamId, knowledgeBaseId)
  const remove = useDeleteKnowledgeBase(teamId)
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)

  if (found.isPending)
    return (
      <div className="flex justify-center p-8">
        <Spinner className="size-6" />
      </div>
    )
  if (notFound(found.error)) {
    return (
      <TeamPageContainer>
        <PageHeader title="Knowledge base not found" subtitle="It may have been deleted." />
        <Link to={`/teams/${teamId}/knowledge-bases`} className={buttonVariants({ variant: 'outline' })}>
          Back to knowledge bases
        </Link>
      </TeamPageContainer>
    )
  }
  if (found.error)
    return (
      <TeamPageContainer>
        <ErrorAlert error={found.error} />
      </TeamPageContainer>
    )
  const kb = found.data
  if (!kb) return null

  return (
    <TeamPageContainer>
      <PageHeader
        title={kb.name}
        subtitle={kb.description || 'Knowledge base'}
        meta={
          <p className="text-sm text-muted-foreground">
            {kb.document_count.toLocaleString()} {kb.document_count === 1 ? 'document' : 'documents'},{' '}
            {kb.page_count.toLocaleString()} {kb.page_count === 1 ? 'page' : 'pages'}
          </p>
        }
        actions={
          canWrite ? (
            <>
              <Button variant="outline" onClick={() => setEditing(true)}>
                <Pencil data-icon="inline-start" />
                Update
              </Button>
              <Button variant="destructive" onClick={() => setDeleting(true)}>
                <Trash2 data-icon="inline-start" />
                Delete
              </Button>
            </>
          ) : null
        }
      />
      <div className="max-w-4xl">
        <ScopeTabs
          teamId={teamId}
          scope={kb.scope}
          knowledgeBaseId={kb.id}
          storageKey={`kb:${kb.id}`}
          canPrepare={canRun}
          before={[{ value: 'documents', label: 'Documents', content: <KnowledgeDocuments teamId={teamId} knowledgeBaseId={kb.id} /> }]}
        />
      </div>
      {editing ? <KnowledgeBaseDialog teamId={teamId} existing={kb} onClose={() => setEditing(false)} /> : null}
      <ConfirmDialog
        open={deleting}
        title="Delete knowledge base"
        message={`Delete "${shortName(kb.name)}"? The documents and their search index stay as they are.`}
        busy={remove.isPending}
        error={remove.error}
        onConfirm={() =>
          remove.mutate(kb.id, {
            onSuccess: () => {
              toast.success('Knowledge base deleted')
              navigate(`/teams/${teamId}/knowledge-bases`, { replace: true })
            },
          })
        }
        onClose={() => {
          setDeleting(false)
          remove.reset()
        }}
      />
    </TeamPageContainer>
  )
}
