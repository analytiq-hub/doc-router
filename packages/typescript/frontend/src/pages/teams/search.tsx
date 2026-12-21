import { BookmarkPlus } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { KnowledgeBaseDialog } from '@/components/KnowledgeBaseDialog'
import { PageHeader } from '@/components/PageHeader'
import { TeamPageContainer } from '@/components/TeamPageContainer'
import { buildScope, emptyScopeForm, ScopeBuilder, type ScopeForm } from '@/components/ScopeBuilder'
import { ScopeTabs } from '@/components/ScopeTabs'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useTeamPermissions } from '@/hooks/useTeamPermissions'
import { CAP_CONFIG_WRITE, CAP_RUNS_EXECUTE } from '@/utils/teamCapabilities'

/** Search the text of documents, or ask about it: the scope (tags, a case, metadata, upload dates)
 * and then a query or a question. Only what the scope covers is read; documents that are not read
 * yet are prepared first (doc-router-delta's docs/design/knowledge-base.md). A scope worth keeping is saved as a
 * knowledge base. */
export default function SearchPage() {
  const { teamId = '' } = useParams()
  const navigate = useNavigate()
  const permissions = useTeamPermissions(teamId)
  const canPrepare = permissions.hasCapability(CAP_RUNS_EXECUTE)
  const canSave = permissions.hasCapability(CAP_CONFIG_WRITE)
  const [form, setForm] = useState<ScopeForm>(emptyScopeForm)
  const [saving, setSaving] = useState(false)
  const caseId = form.caseChoice && 'id' in form.caseChoice ? form.caseChoice.id : null
  const scope = useMemo(() => buildScope({ ...form, caseId }), [form, caseId])

  return (
    <TeamPageContainer>
      <PageHeader title="Search" subtitle="Search the text of documents, by meaning and by words, or ask about it." />
      <div className="flex max-w-4xl flex-col gap-6">
        <Card>
          <CardHeader>
            <CardTitle>What to search</CardTitle>
            <CardDescription>
              Choose a case, tags, or a filter. A search covers a few thousand pages at most, so narrow it as much as you can.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <ScopeBuilder teamId={teamId} form={form} onChange={setForm} />
            {canSave ? (
              <div>
                <Button variant="outline" size="sm" disabled={scope === null} onClick={() => setSaving(true)}>
                  <BookmarkPlus data-icon="inline-start" />
                  Save as a knowledge base
                </Button>
              </div>
            ) : null}
          </CardContent>
        </Card>
        <ScopeTabs
          teamId={teamId}
          scope={scope}
          storageKey={`scope:${JSON.stringify(scope)}`}
          canPrepare={canPrepare}
        />
      </div>
      {saving ? (
        <KnowledgeBaseDialog
          teamId={teamId}
          initialScope={scope}
          onClose={() => setSaving(false)}
          onSaved={(saved) => navigate(`/teams/${teamId}/knowledge-bases/${saved.id}`)}
        />
      ) : null}
    </TeamPageContainer>
  )
}
