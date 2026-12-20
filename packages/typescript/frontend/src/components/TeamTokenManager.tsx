'use client'

import { Copy, Trash2 } from 'lucide-react'
import React, { useCallback, useEffect, useMemo, useState } from 'react'
import type { AccessToken, CreateTokenRequest } from '@docrouter/sdk'

import { ErrorAlert } from '@/components/ErrorAlert'
import { FormDialog } from '@/components/FormDialog'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useAppSession } from '@/contexts/AppSessionContext'
import { useTeam } from '@/contexts/TeamContext'
import { useTeamCapability } from '@/hooks/useTeamPermissions'
import { CAP_TEAM_ADMIN } from '@/utils/teamCapabilities'
import { isSysAdmin } from '@/utils/roles'
import { DocRouterAccountApi } from '@/utils/api'
import { copyToClipboard } from '@/utils/clipboard'
import { formatLocalDate } from '@/utils/date'

const TeamTokenManager: React.FC = () => {
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), [])
  const { currentTeam } = useTeam()
  const teamId = currentTeam?.id
  const { session } = useAppSession()
  const { hasCapability: isTeamAdmin } = useTeamCapability(teamId, CAP_TEAM_ADMIN)
  // Team admins (and sysadmins) see and can revoke every member's tokens in this team.
  const manageAll = isTeamAdmin || isSysAdmin(session)

  const [tokens, setTokens] = useState<AccessToken[]>([])
  const [openModal, setOpenModal] = useState(false)
  const [newTokenName, setNewTokenName] = useState('')
  const [tokenLifetime, setTokenLifetime] = useState('90')
  const [newToken, setNewToken] = useState<AccessToken | null>(null)
  const [showTokenModal, setShowTokenModal] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  const loadTokens = useCallback(async () => {
    if (!teamId) return
    try {
      const tokensData = await docRouterAccountApi.getTeamTokens(teamId, { allMembers: manageAll })
      setTokens(tokensData)
    } catch (err) {
      console.error('Error fetching tokens:', err)
    }
  }, [teamId, docRouterAccountApi, manageAll])

  useEffect(() => {
    void loadTokens()
  }, [loadTokens])

  const createToken = async () => {
    if (!teamId) {
      setError('No team selected')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const trimmedName = newTokenName.trim()
      const ownId = session?.user?.id
      if (tokens.some((token) => token.name === trimmedName && token.user_id === ownId)) {
        setError('A token with this name already exists. Please choose a different name.')
        return
      }
      const lifetime = tokenLifetime.trim() === '' ? 0 : parseInt(tokenLifetime, 10)
      const request: CreateTokenRequest = { name: trimmedName, lifetime }
      const response = await docRouterAccountApi.createTeamToken(request, teamId)
      setNewToken(response)
      setShowTokenModal(true)
      setOpenModal(false)
      setNewTokenName('')
      setTokenLifetime('90')
    } catch (err) {
      console.error('Error creating token:', err)
      setError('An error occurred while creating the token. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  const saveToken = async () => {
    setNewToken(null)
    setShowTokenModal(false)
    await loadTokens()
  }

  const handleDeleteToken = async (tokenId: string) => {
    if (!teamId) return
    try {
      await docRouterAccountApi.deleteTeamToken(tokenId, teamId)
      setTokens(tokens.filter((token) => token.id !== tokenId))
    } catch (err) {
      console.error('Error deleting token:', err)
      setError('Failed to delete token')
    }
  }

  return (
    <div className="space-y-4">
      <Button type="button" variant="outline" onClick={() => setOpenModal(true)} disabled={!teamId}>
        Generate team token
      </Button>
      <ErrorAlert error={error} />
      <div className="rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Comment</TableHead>
              {manageAll ? <TableHead>Owner</TableHead> : null}
              <TableHead>Token</TableHead>
              <TableHead>Created</TableHead>
              <TableHead>Expiration</TableHead>
              <TableHead className="w-12" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {tokens.map((token) => (
              <TableRow key={token.id}>
                <TableCell>{token.name}</TableCell>
                {manageAll ? (
                  <TableCell>{token.user_email || token.user_name || token.user_id}</TableCell>
                ) : null}
                <TableCell className="font-mono text-xs">
                  {token.token ? `${token.token}…` : '—'}
                </TableCell>
                <TableCell>{formatLocalDate(token.created_at)}</TableCell>
                <TableCell>
                  {token.lifetime
                    ? formatLocalDate(
                        new Date(
                          new Date(token.created_at).getTime() + token.lifetime * 24 * 60 * 60 * 1000,
                        ),
                      )
                    : 'None'}
                </TableCell>
                <TableCell className="text-right">
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    onClick={() => void handleDeleteToken(token.id)}
                    aria-label="Delete token"
                  >
                    <Trash2 className="size-4 text-destructive" />
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      {openModal ? (
        <FormDialog
          title="Generate team token"
          submitLabel="Generate"
          submitDisabled={!newTokenName.trim()}
          busy={busy}
          error={error}
          onSubmit={() => void createToken()}
          onClose={() => setOpenModal(false)}
        >
          <Field>
            <FieldLabel htmlFor="team-token-comment">Comment</FieldLabel>
            <Input
              id="team-token-comment"
              value={newTokenName}
              onChange={(e) => setNewTokenName(e.target.value)}
              placeholder="What is this token for?"
              autoFocus
            />
          </Field>
          <Field>
            <FieldLabel htmlFor="team-token-lifetime">Lifetime (days)</FieldLabel>
            <Input
              id="team-token-lifetime"
              type="number"
              value={tokenLifetime}
              onChange={(e) => setTokenLifetime(e.target.value)}
            />
            <FieldDescription>Leave empty for no expiration.</FieldDescription>
          </Field>
        </FormDialog>
      ) : null}

      <Dialog open={showTokenModal} onOpenChange={(open) => !open && void saveToken()}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New token created</DialogTitle>
            <DialogDescription>Copy your new token. It is shown only once.</DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-2 rounded-md bg-muted p-3">
            <p className="min-w-0 flex-1 font-mono text-xs leading-relaxed break-all [overflow-wrap:anywhere]">
              {newToken?.token}
            </p>
            <Button
              type="button"
              variant="outline"
              size="icon-sm"
              className="shrink-0"
              onClick={() => newToken?.token && void copyToClipboard(newToken.token)}
              aria-label="Copy token"
            >
              <Copy className="size-4" />
            </Button>
          </div>
          <DialogFooter>
            <Button type="button" onClick={() => void saveToken()}>
              Done
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

export default TeamTokenManager
