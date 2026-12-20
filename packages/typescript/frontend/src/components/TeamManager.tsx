'use client'

import { Pencil, Trash2 } from 'lucide-react'
import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { isAxiosError } from 'axios'
import type { CreateTeamRequest, Team } from '@docrouter/sdk'

import { ConfirmDialog } from '@/components/ConfirmDialog'
import { DataTable, type DataTableColumn, type PaginationModel } from '@/components/data-table'
import { ErrorAlert } from '@/components/ErrorAlert'
import { FormDialog } from '@/components/FormDialog'
import { RowActionsMenu } from '@/components/RowActionsMenu'
import { SearchInput } from '@/components/SearchInput'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { SettingsPageHeader } from '@/components/SettingsPageHeader'
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useDebounced } from '@/lib/useDebounced'
import { useAppSession } from '@/contexts/AppSessionContext'
import { useTeam } from '@/contexts/TeamContext'
import { DocRouterAccountApi } from '@/utils/api'
import { formatLocalDate } from '@/utils/date'
import { isTeamAdmin, isSysAdmin } from '@/utils/roles'
import { useDeploymentMode } from '@/hooks/useDeploymentMode'

const teamTypeBadge = (type: Team['type']) => {
  const label = type.charAt(0).toUpperCase() + type.slice(1)
  if (type === 'enterprise') return <Badge variant="secondary">{label}</Badge>
  if (type === 'business') return <Badge>{label}</Badge>
  return <Badge variant="outline">{label}</Badge>
}

function CreateTeamDialog({
  sysAdmin,
  onClose,
  onAdd,
}: {
  sysAdmin: boolean
  onClose: () => void
  onAdd: (body: CreateTeamRequest) => Promise<void>
}) {
  const [name, setName] = useState('')
  const [type, setType] = useState<'individual' | 'business' | 'enterprise'>('individual')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  // AWS Marketplace: every team is Enterprise (billed through AWS, no plans).
  const { isAwsMarketplace } = useDeploymentMode()

  useEffect(() => {
    if (isAwsMarketplace) setType('enterprise')
    else if (!sysAdmin && type === 'enterprise') setType('individual')
  }, [isAwsMarketplace, sysAdmin, type])

  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      await onAdd({ name: name.trim(), type })
      onClose()
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  return (
    <FormDialog
      title="Create team"
      description={
        isAwsMarketplace
          ? 'Teams are on the Enterprise plan, billed through AWS Marketplace.'
          : 'A subscription plan is applied automatically based on team type.'
      }
      submitLabel="Create"
      submitDisabled={!name.trim()}
      busy={busy}
      error={error}
      onSubmit={() => void submit()}
      onClose={onClose}
    >
      <Field>
        <FieldLabel htmlFor="team-name">Name</FieldLabel>
        <Input
          id="team-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Team name"
          autoFocus
          required
        />
      </Field>
      {!isAwsMarketplace && (
      <Field>
        <FieldLabel htmlFor="team-type">Type</FieldLabel>
        <Select value={type} onValueChange={(v) => setType(v as typeof type)}>
          <SelectTrigger id="team-type" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="individual">Individual</SelectItem>
            <SelectItem value="business">Business</SelectItem>
            {sysAdmin ? (
              <SelectItem value="enterprise">Enterprise</SelectItem>
            ) : (
              <SelectItem value="enterprise" disabled>
                Enterprise (admin only)
              </SelectItem>
            )}
          </SelectContent>
        </Select>
        {!sysAdmin ? (
          <FieldDescription>Enterprise teams can only be created by system administrators.</FieldDescription>
        ) : null}
      </Field>
      )}
    </FormDialog>
  )
}

const TeamManager: React.FC = () => {
  const { session } = useAppSession()
  const { refreshTeams } = useTeam()
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), [])

  const [teams, setTeams] = useState<Team[]>([])
  const [loading, setLoading] = useState(true)
  const [totalCount, setTotalCount] = useState(0)
  const [error, setError] = useState<unknown>(null)
  const [deleteId, setDeleteId] = useState<string | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [isAddOpen, setIsAddOpen] = useState(false)
  const [teamSearch, setTeamSearch] = useState('')
  const [memberSearch, setMemberSearch] = useState('')
  const debouncedTeamSearch = useDebounced(teamSearch.trim())
  const debouncedMemberSearch = useDebounced(memberSearch.trim())
  const [pagination, setPagination] = useState<PaginationModel>({ page: 0, pageSize: 10 })

  const fetchTeams = useCallback(async () => {
    setLoading(true)
    try {
      const response = await docRouterAccountApi.listTeams({
        skip: pagination.page * pagination.pageSize,
        limit: pagination.pageSize,
        nameSearch: debouncedTeamSearch || undefined,
        memberSearch: debouncedMemberSearch || undefined,
      })
      setTeams(response.teams)
      setTotalCount(response.total_count || 0)
    } catch (err) {
      if (isAxiosError(err)) console.error('Error fetching teams:', err.response?.data)
    } finally {
      setLoading(false)
    }
  }, [pagination, debouncedTeamSearch, debouncedMemberSearch, docRouterAccountApi])

  useEffect(() => {
    void fetchTeams()
  }, [fetchTeams])

  useEffect(() => {
    setPagination((p) => ({ ...p, page: 0 }))
  }, [debouncedTeamSearch, debouncedMemberSearch])

  const handleAddTeam = async (team: CreateTeamRequest) => {
    const isDuplicate = teams.some(
      (existing) => existing.name.toLowerCase() === team.name.toLowerCase(),
    )
    if (isDuplicate) {
      throw new Error(`A team named "${team.name}" already exists`)
    }
    await docRouterAccountApi.createTeam(team)
    await fetchTeams()
    await refreshTeams()
  }

  const confirmDelete = async () => {
    if (!deleteId) return
    setDeleteBusy(true)
    setError(null)
    try {
      await docRouterAccountApi.deleteTeam(deleteId)
      setTeams((prev) => prev.filter((o) => o.id !== deleteId))
      setDeleteId(null)
      await refreshTeams()
    } catch (err) {
      setError(err)
    } finally {
      setDeleteBusy(false)
    }
  }

  const columns: DataTableColumn<Team>[] = useMemo(
    () => [
      {
        field: 'name',
        headerName: 'Name',
        flex: 1,
        minWidth: 160,
        renderCell: ({ row }) => (
          <Link
            to={`/settings/teams/${row.id}`}
            className="font-medium text-primary hover:underline"
          >
            {row.name}
          </Link>
        ),
      },
      {
        field: 'type',
        headerName: 'Type',
        width: 130,
        renderCell: ({ row }) => teamTypeBadge(row.type),
      },
      {
        field: 'members',
        headerName: 'Members',
        width: 120,
        sortable: false,
        valueGetter: (_v, row) => row.members?.length ?? 0,
        renderCell: ({ row }) => <span>{row.members?.length ?? 0}</span>,
      },
      {
        field: 'created_at',
        headerName: 'Created',
        width: 140,
        renderCell: ({ row }) => formatLocalDate(row.created_at),
      },
      {
        field: 'actions',
        headerName: '',
        width: 52,
        sortable: false,
        hideable: false,
        resizable: false,
        renderCell: ({ row }) => {
          const canAdmin = isTeamAdmin(row, session) || isSysAdmin(session)
          if (!canAdmin) return null
          return (
            <RowActionsMenu
              label={`Actions for ${row.name}`}
              actions={[
                {
                  label: 'Edit',
                  icon: Pencil,
                  to: `/settings/teams/${row.id}`,
                },
                {
                  label: 'Delete',
                  icon: Trash2,
                  destructive: true,
                  onSelect: () => setDeleteId(row.id),
                },
              ]}
            />
          )
        },
      },
    ],
    [session],
  )

  const rangeStart = pagination.page * pagination.pageSize + 1
  const rangeEnd = pagination.page * pagination.pageSize + teams.length

  return (
    <div className="flex flex-col gap-4">
      <SettingsPageHeader
        title="Your teams"
        subtitle="Teams you belong to. Open one to manage its settings."
        actions={
          <Button type="button" onClick={() => setIsAddOpen(true)}>
            Add team
          </Button>
        }
      />
      <div className="flex flex-col gap-4">
        <ErrorAlert error={error} />
        <div className="flex flex-col gap-3 sm:flex-row">
          <SearchInput
            className="w-full sm:flex-1"
            value={teamSearch}
            onChange={setTeamSearch}
            placeholder="Search by team name…"
          />
          <SearchInput
            className="w-full sm:flex-1"
            value={memberSearch}
            onChange={setMemberSearch}
            placeholder="Search by member name or email…"
          />
        </div>
        <DataTable
          rows={teams}
          columns={columns}
          loading={loading}
          rowCount={totalCount}
          paginationModel={pagination}
          onPaginationModelChange={setPagination}
          pageSizeOptions={[10, 25, 50]}
        />
        <p className="text-sm text-muted-foreground">
          {loading
            ? 'Loading…'
            : teams.length > 0
              ? `Showing ${rangeStart}–${rangeEnd} of ${totalCount} teams`
              : 'No teams found'}
        </p>
      </div>

      {isAddOpen ? (
        <CreateTeamDialog
          sysAdmin={isSysAdmin(session)}
          onClose={() => setIsAddOpen(false)}
          onAdd={handleAddTeam}
        />
      ) : null}

      <ConfirmDialog
        open={Boolean(deleteId)}
        title="Delete team"
        message="Are you sure you want to delete this team? This action cannot be undone."
        confirmLabel="Delete"
        busy={deleteBusy}
        error={deleteBusy ? null : error}
        onConfirm={() => void confirmDelete()}
        onClose={() => setDeleteId(null)}
      />
    </div>
  )
}

export default TeamManager
