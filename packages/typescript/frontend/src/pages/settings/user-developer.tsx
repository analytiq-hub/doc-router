import { Navigate } from 'react-router-dom'

/** Account tokens, team tokens, and webhooks are items in the settings menu. */
export default function DeveloperPage() {
  return <Navigate to="/settings/user/developer/account-access-tokens" replace />
}
