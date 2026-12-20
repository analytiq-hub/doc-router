import { useParams } from 'react-router-dom'

import Dashboard from '@/components/Dashboard'
import { TeamPageContainer } from '@/components/TeamPageContainer'

export function TeamDashboard() {
  const { teamId } = useParams()
  if (!teamId) return null
  return (
    <TeamPageContainer>
      <Dashboard teamId={teamId} />
    </TeamPageContainer>
  )
}
