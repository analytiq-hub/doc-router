import React, { useEffect, useMemo, useState } from 'react'
import { DocRouterTeamApi } from '@/utils/api'
import { Prompt } from '@docrouter/sdk'
import { getApiErrorMsg } from '@/utils/api'
import { RevisionVersionSelector } from '@/components/RevisionVersionSelector'

interface PromptVersionSelectorProps {
  teamId: string
  promptId: string
  currentVersion: number
  onVersionSelect: (promptRevId: string, version: number) => void
}

const PromptVersionSelector: React.FC<PromptVersionSelectorProps> = ({
  teamId,
  promptId,
  currentVersion,
  onVersionSelect,
}) => {
  const docRouterTeamApi = useMemo(() => new DocRouterTeamApi(teamId), [teamId])
  const [versions, setVersions] = useState<Prompt[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [selectedVersion, setSelectedVersion] = useState<number>(currentVersion)

  useEffect(() => {
    const loadVersions = async () => {
      setIsLoading(true)
      setError(null)
      try {
        const response = await docRouterTeamApi.listPromptVersions({ promptId })
        const sorted = response.prompts.sort((a, b) => b.prompt_version - a.prompt_version)
        setVersions(sorted)
      } catch (err) {
        const errorMsg = getApiErrorMsg(err) || 'Failed to load prompt versions'
        setError(errorMsg)
        console.error('Error loading prompt versions:', err)
      } finally {
        setIsLoading(false)
      }
    }

    if (promptId) {
      void loadVersions()
    }
  }, [promptId, docRouterTeamApi])

  useEffect(() => {
    setSelectedVersion(currentVersion)
  }, [currentVersion])

  const options = useMemo(
    () =>
      versions.map((version) => ({
        version: version.prompt_version,
        revId: version.prompt_revid,
        createdAt: version.created_at,
      })),
    [versions],
  )

  return (
    <RevisionVersionSelector
      versions={options}
      currentVersion={currentVersion}
      selectedVersion={selectedVersion}
      loading={isLoading}
      error={error}
      onSelect={(revId, version) => {
        setSelectedVersion(version)
        onVersionSelect(revId, version)
      }}
    />
  )
}

export default PromptVersionSelector