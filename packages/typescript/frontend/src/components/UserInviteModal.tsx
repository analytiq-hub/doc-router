'use client'

import debounce from 'lodash/debounce'
import React, { useCallback, useEffect, useMemo, useState } from 'react'
import type { Team } from '@docrouter/sdk'
import { toast } from 'sonner'

import { FormDialog } from '@/components/FormDialog'
import { InvitationLinkDialog } from '@/components/InvitationLinkDialog'
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { DocRouterAccountApi } from '@/utils/api'
import { toastActionError } from '@/utils/toastActionError'

interface UserInviteModalProps {
  open: boolean
  onClose: () => void
  onInvited: () => void
}

const UserInviteModal: React.FC<UserInviteModalProps> = ({ open, onClose, onInvited }) => {
  const [email, setEmail] = useState('')
  const [selectedTeam, setSelectedTeam] = useState<Team | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [searchResults, setSearchResults] = useState<Team[]>([])
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [isSearching, setIsSearching] = useState(false)
  const [error, setError] = useState<unknown>(null)
  // Created but not emailed (email not configured): show the link to share.
  const [shareLink, setShareLink] = useState<{ email: string; url: string } | null>(null)
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), [])

  const searchTeams = useCallback(
    (query: string) => {
      if (!query) {
        setSearchResults([])
        return
      }
      setIsSearching(true)
      void docRouterAccountApi
        .listTeams({ nameSearch: query, limit: 20 })
        .then((response) => {
          setSearchResults(
            response.teams.filter((team) => team.type === 'business' || team.type === 'enterprise'),
          )
        })
        .catch((err) => {
          console.error('Failed to search teams:', err)
          toastActionError('Failed to search teams', err)
        })
        .finally(() => setIsSearching(false))
    },
    [docRouterAccountApi],
  )

  useEffect(() => {
    const debouncedSearch = debounce(searchTeams, 300)
    debouncedSearch(searchQuery)
    return () => debouncedSearch.cancel()
  }, [searchQuery, searchTeams])

  useEffect(() => {
    if (!open) {
      setEmail('')
      setSelectedTeam(null)
      setSearchQuery('')
      setError(null)
    }
  }, [open])

  if (!open) return null

  const submit = async () => {
    if (!email) {
      toast.error('Please enter an email address')
      return
    }
    setIsSubmitting(true)
    setError(null)
    try {
      const invitation = await docRouterAccountApi.createInvitation({
        email,
        team_id: selectedTeam?.id,
      })
      if (invitation.email_sent === false && invitation.invitation_url) {
        setShareLink({ email, url: invitation.invitation_url })
        return
      }
      toast.success('Invitation sent successfully')
      onInvited()
      onClose()
    } catch (err) {
      console.error('Invitation error:', err)
      setError(err)
      toastActionError('Failed to send invitation', err)
    } finally {
      setIsSubmitting(false)
    }
  }

  if (shareLink) {
    return (
      <InvitationLinkDialog
        email={shareLink.email}
        url={shareLink.url}
        onClose={() => {
          setShareLink(null)
          onInvited()
          onClose()
        }}
      />
    )
  }

  return (
    <FormDialog
      title="Invite user"
      submitLabel={isSubmitting ? 'Sending…' : 'Send invitation'}
      submitDisabled={!email || isSubmitting}
      busy={isSubmitting}
      error={error}
      onSubmit={() => void submit()}
      onClose={onClose}
    >
      <Field>
        <FieldLabel htmlFor="invite-email">Email</FieldLabel>
        <Input
          id="invite-email"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="Email address"
          required
        />
      </Field>
      <Field>
        <FieldLabel htmlFor="invite-team-search">Add to team (optional)</FieldLabel>
        <Input
          id="invite-team-search"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="Search teams…"
        />
        {searchQuery ? (
          <p className="mt-2 max-h-40 overflow-y-auto rounded-md border text-sm">
            {isSearching ? (
              <span className="block p-2 text-muted-foreground">Searching…</span>
            ) : searchResults.length > 0 ? (
              searchResults.map((team) => (
                <button
                  key={team.id}
                  type="button"
                  onClick={() => {
                    setSelectedTeam(team)
                    setSearchQuery('')
                  }}
                  className="flex w-full items-center justify-between border-b px-3 py-2 text-left last:border-0 hover:bg-muted/60"
                >
                  <span>{team.name}</span>
                  <span className="text-xs text-muted-foreground">{team.type}</span>
                </button>
              ))
            ) : (
              <span className="block p-2 text-muted-foreground">No teams found</span>
            )}
          </p>
        ) : null}
        {selectedTeam ? (
          <div className="mt-2 flex items-center justify-between rounded-md bg-muted/50 px-3 py-2 text-sm">
            <span>{selectedTeam.name}</span>
            <Button type="button" variant="ghost" size="sm" onClick={() => setSelectedTeam(null)}>
              Remove
            </Button>
          </div>
        ) : (
          <FieldDescription>Only business and enterprise teams are listed.</FieldDescription>
        )}
      </Field>
    </FormDialog>
  )
}

export default UserInviteModal
