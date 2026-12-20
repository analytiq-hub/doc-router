'use client'

import { Plus } from 'lucide-react'
import { useCallback, useRef } from 'react'

import TagList from '@/components/TagList'
import { PageHeader } from '@/components/PageHeader'
import { Button } from '@/components/ui/button'
import { useRouteParams } from '@/utils/useRouteParams'
import { useTeamCapability } from '@/hooks/useTeamPermissions'
import { CAP_CONFIG_WRITE } from '@/utils/teamCapabilities'

export default function TagsPage(props: { params: Promise<{ teamId: string }> }) {
  const { teamId } = useRouteParams(props)
  const { hasCapability: canConfigWrite } = useTeamCapability(teamId, CAP_CONFIG_WRITE)
  const newTagRef = useRef<(() => void) | null>(null)
  const registerNewTag = useCallback((open: () => void) => {
    newTagRef.current = open
  }, [])

  return (
    <div className="mx-auto max-w-6xl p-4">
      <PageHeader
        title="Tags"
        subtitle="Tags determine which prompts run on which documents."
        actions={
          canConfigWrite ? (
            <Button onClick={() => newTagRef.current?.()} data-tour="tag-create">
              <Plus data-icon="inline-start" />
              New tag
            </Button>
          ) : null
        }
      />
      <TagList teamId={teamId} registerNewTag={registerNewTag} />
    </div>
  )
}
