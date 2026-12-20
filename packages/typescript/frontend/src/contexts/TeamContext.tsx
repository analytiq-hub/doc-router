'use client'

import React, { createContext, useContext, useState, useEffect, useCallback, useMemo, useRef } from 'react'
import { DocRouterAccountApi } from '@/utils/api';
import { fetchTeamPermissionsMe } from '@/utils/teamPermissionsMe';
import { Team } from '@docrouter/sdk'
import { useAppSession } from '@/contexts/AppSessionContext'
import { AppSession } from '@/types/AppSession'
import { usePathname } from '@/utils/appRouter'
import { teamSwitchNavigation, rememberTeam } from '@/utils/teamSwitch'
import { useLocation, useNavigate } from 'react-router-dom'

interface TeamContextType {
  teams: Team[]
  currentTeam: Team | null
  setCurrentTeam: (team: Team) => void
  switchTeam: (teamId: string) => void
  refreshTeams: () => Promise<void>
  isLoading: boolean
  /** Effective team capabilities for the current user (from GET .../permissions/me). */
  capabilities: string[]
  permissionGroupIds: string[]
  persona: string | null
  capabilitiesLoading: boolean
  refreshCapabilities: () => Promise<void>
}

export const TeamContext = createContext<TeamContextType>({
  teams: [],
  currentTeam: null,
  setCurrentTeam: () => {},
  switchTeam: () => {},
  refreshTeams: async () => {},
  isLoading: true,
  capabilities: [],
  permissionGroupIds: [],
  persona: null,
  capabilitiesLoading: false,
  refreshCapabilities: async () => {},
})

export const useTeam = () => useContext(TeamContext)

export const useTeamCapabilities = () => {
  const ctx = useContext(TeamContext)
  return {
    capabilities: ctx.capabilities,
    permissionGroupIds: ctx.permissionGroupIds,
    persona: ctx.persona,
    loading: ctx.capabilitiesLoading,
    refreshCapabilities: ctx.refreshCapabilities,
  }
}

export const TeamProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [teams, setTeams] = useState<Team[]>([])
  const [currentTeam, setCurrentTeam] = useState<Team | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [capabilities, setCapabilities] = useState<string[]>([])
  const [permissionGroupIds, setPermissionGroupIds] = useState<string[]>([])
  const [persona, setPersona] = useState<string | null>(null)
  const [capabilitiesLoading, setCapabilitiesLoading] = useState(false)
  const pathname = usePathname()
  const location = useLocation()
  const navigate = useNavigate()
  const { session, status } = useAppSession()
  const docRouterAccountApi = useMemo(() => new DocRouterAccountApi(), [])
  const fetchInFlightRef = useRef(false)

  useEffect(() => {
    if (status === 'loading') return;

    const appSession = session as AppSession | null;
    if (!appSession?.user?.id) {
      setTeams([]);
      setCurrentTeam(null);
      setIsLoading(false);
      fetchInFlightRef.current = false;
      return;
    }

    // Set synchronously before any await so React 18 Strict Mode double-invocation doesn't trigger duplicate fetches
    if (fetchInFlightRef.current) return;
    fetchInFlightRef.current = true;

    const fetchTeams = async () => {
      try {
        // Workspace team list (header switcher): memberships only, including for sysadmins.
        // Sysadmins manage other teams via Settings → Teams, not the switcher.
        const response = await docRouterAccountApi.listTeams({ userId: appSession.user.id, limit: 50 });
        setTeams(response.teams);
      } catch (error) {
        console.error('Failed to fetch teams:', error);
      } finally {
        setIsLoading(false);
        fetchInFlightRef.current = false;
      }
    };

    fetchTeams();
  }, [session, status, docRouterAccountApi]);

  // Sync currentTeam with URL path - this is the source of truth when on team pages
  useEffect(() => {
    if (teams.length === 0) return

    // Extract team ID directly from pathname (not via callback to avoid stale closure)
    let teamIdFromPath: string | null = null
    const teamsMatch = pathname.match(/^\/teams\/([^\/]+)/)
    if (teamsMatch) {
      teamIdFromPath = teamsMatch[1]
    } else {
      const settingsMatch = pathname.match(/^\/settings\/teams\/([^\/]+)/)
      if (settingsMatch) {
        teamIdFromPath = settingsMatch[1]
      }
    }

    if (teamIdFromPath) {
      // Sync switcher to URL only for teams the user belongs to (/teams/... or member settings edit).
      const teamFromPath = teams.find(team => team.id === teamIdFromPath)
      if (teamFromPath) {
        setCurrentTeam(prev => {
          if (prev?.id === teamFromPath.id) return prev
          localStorage.setItem('currentTeamId', teamFromPath.id)
          return teamFromPath
        })
        return
      }
    }

    // Not on a team-specific page - preserve current selection if valid
    setCurrentTeam(prev => {
      if (prev && teams.some(team => team.id === prev.id)) {
        return prev
      }

      // Fallback to stored team
      const storedTeamId = localStorage.getItem('currentTeamId')
      if (storedTeamId) {
        const storedTeam = teams.find(w => w.id === storedTeamId)
        if (storedTeam) {
          return storedTeam
        }
      }

      // Last resort: use first team
      localStorage.setItem('currentTeamId', teams[0].id)
      return teams[0]
    })
  }, [teams, pathname])

  const switchTeam = useCallback(
    (teamId: string) => {
      const team = teams.find((w) => w.id === teamId)
      if (!team) return

      setCurrentTeam(team)
      rememberTeam(teamId)

      const next = teamSwitchNavigation(location.pathname, location.search, teamId)
      if (next.type === 'navigate') {
        navigate(next.path, { replace: next.replace ?? false })
      }
    },
    [teams, location.pathname, location.search, navigate],
  )

  const refreshTeams = useCallback(async () => {
    try {
      const appSession = session as AppSession | null;
      if (!appSession?.user?.id) {
        console.warn('No user ID found in session');
        return;
      }

      const response = await docRouterAccountApi.listTeams({ userId: appSession.user.id, limit: 50 });
      setTeams(response.teams);
    } catch (error) {
      console.error('Failed to refresh teams:', error);
    }
  }, [session, docRouterAccountApi])

  const refreshCapabilities = useCallback(async () => {
    const appSession = session as AppSession | null
    let teamId = currentTeam?.id
    const teamsMatch = pathname.match(/^\/teams\/([^/]+)/)
    if (teamsMatch) {
      teamId = teamsMatch[1]
    } else {
      const settingsMatch = pathname.match(/^\/settings\/teams\/([^/]+)/)
      if (settingsMatch) {
        teamId = settingsMatch[1]
      }
    }
    if (!teamId) {
      setCapabilities([])
      setPermissionGroupIds([])
      setPersona(null)
      setCapabilitiesLoading(false)
      return
    }
    if (!appSession?.user?.id) {
      setCapabilities([])
      setPermissionGroupIds([])
      setPersona(null)
      setCapabilitiesLoading(true)
      return
    }
    setCapabilities([])
    setPermissionGroupIds([])
    setPersona(null)
    setCapabilitiesLoading(true)
    try {
      const data = await fetchTeamPermissionsMe(teamId, appSession.user.id)
      setCapabilities(data.capabilities ?? [])
      setPermissionGroupIds(data.permission_group_ids ?? [])
      setPersona(data.persona ?? null)
    } catch (error) {
      console.error('Failed to load team capabilities:', error)
      setCapabilities([])
      setPermissionGroupIds([])
      setPersona(null)
    } finally {
      setCapabilitiesLoading(false)
    }
  }, [currentTeam?.id, session, pathname])

  useEffect(() => {
    void refreshCapabilities()
  }, [refreshCapabilities])

  return (
    <TeamContext.Provider value={{
      teams,
      currentTeam,
      setCurrentTeam,
      switchTeam,
      refreshTeams,
      isLoading,
      capabilities,
      permissionGroupIds,
      persona,
      capabilitiesLoading,
      refreshCapabilities,
    }}>
      {children}
    </TeamContext.Provider>
  )
} 