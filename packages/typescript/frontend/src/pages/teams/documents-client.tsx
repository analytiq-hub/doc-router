'use client'

import { ArrowLeft, Plus } from 'lucide-react'
import { Link } from 'react-router-dom'

import TeamDocumentList from '@/components/TeamDocumentList'
import DocumentUpload from '@/components/DocumentUpload'
import { DocumentUploadInfoTooltip } from '@/components/DocumentUploadInfoTooltip'
import { PageHeader } from '@/components/PageHeader'
import { useSearchParams, useRouter } from '@/utils/appRouter'
import { useTeamCapability, useTeamCapabilityTabGuard } from '@/hooks/useTeamPermissions'
import { CAP_DOCUMENTS_WRITE } from '@/utils/teamCapabilities'
import { TeamPageContainer } from '@/components/TeamPageContainer'
import { Button } from '@/components/ui/button'
import { docsListPath, docsUploadPath } from '@/utils/documentsRoutes'

interface DocumentsPageClientProps {
  teamId: string
}

export default function DocumentsPageClient({ teamId }: DocumentsPageClientProps) {
  const searchParams = useSearchParams()
  const router = useRouter()
  const tab = searchParams.get('tab')
  const caseIdFromQuery = searchParams.get('case_id') ?? undefined
  const listPath = docsListPath(teamId, caseIdFromQuery)
  const uploadPath = docsUploadPath(teamId, caseIdFromQuery)
  const { hasCapability: canUpload, loading: capabilitiesLoading } = useTeamCapability(
    teamId,
    CAP_DOCUMENTS_WRITE,
  )
  useTeamCapabilityTabGuard(teamId, tab ?? '', 'upload', listPath, CAP_DOCUMENTS_WRITE)

  if (tab === 'upload' && canUpload) {
    return (
      <TeamPageContainer>
        <div className="mb-6">
          <Button variant="ghost" render={<Link to={listPath} />}>
            <ArrowLeft data-icon="inline-start" />
            Back to documents
          </Button>
        </div>
        <PageHeader
          title="Upload documents"
          titleAdornment={<DocumentUploadInfoTooltip />}
          subtitle="Add files to process with prompts. Tags and metadata on upload apply to each document."
        />
        <DocumentUpload teamId={teamId} defaultCaseId={caseIdFromQuery} />
      </TeamPageContainer>
    )
  }

  return (
    <TeamPageContainer data-tour="documents">
      <PageHeader
        title="Documents"
        subtitle="Browse uploaded files, rerun extraction, and manage tags and metadata."
        actions={
          !capabilitiesLoading && canUpload ? (
            <Button onClick={() => router.push(uploadPath)} data-tour="upload-documents">
              <Plus data-icon="inline-start" />
              Upload documents
            </Button>
          ) : null
        }
      />
      <TeamDocumentList teamId={teamId} initialCaseIdFilter={caseIdFromQuery} />
    </TeamPageContainer>
  )
}
