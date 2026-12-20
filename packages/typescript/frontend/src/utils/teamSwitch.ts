export const CURRENT_TEAM_STORAGE_KEY = 'currentTeamId'

export function rememberTeam(teamId: string): void {
  localStorage.setItem(CURRENT_TEAM_STORAGE_KEY, teamId)
}

export type TeamSwitchNavigation =
  | { type: 'none' }
  | { type: 'navigate'; path: string; replace?: boolean }

/**
 * After the header team switcher: a team settings page stays on the same page of the
 * other team. Every other page lands on the new team's dashboard.
 */
export function teamSwitchNavigation(
  pathname: string,
  search: string,
  teamId: string,
): TeamSwitchNavigation {
  const settingsTeam = pathname.match(/^\/settings\/teams\/[^/]+(\/.*)?$/)
  if (settingsTeam) {
    return {
      type: 'navigate',
      path: `/settings/teams/${teamId}${settingsTeam[1] ?? ''}${search}`,
      replace: true,
    }
  }
  return {
    type: 'navigate',
    path: `/teams/${teamId}/dashboard`,
    replace: true,
  }
}
