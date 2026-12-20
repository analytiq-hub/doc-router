/** @vitest-environment node */
import { describe, expect, it } from 'vitest'

import { settingsItemActive, settingsNavGroups } from './SettingsNav'

describe('settingsNavGroups', () => {
  it('includes team General, Users, OCR, and system Queues when a team and sysadmin are present', () => {
    const groups = settingsNavGroups({
      teamId: 'team-1',
      teamName: 'Acme',
      isSysadmin: true,
    })
    const team = groups.find((g) => g.key === 'team')
    const system = groups.find((g) => g.key === 'system')
    expect(team?.items.map((i) => i.to)).toEqual(
      expect.arrayContaining([
        '/settings/teams/team-1',
        '/settings/teams/team-1/users',
        '/settings/teams/team-1/ocr',
        '/settings/teams/team-1/subscription',
      ]),
    )
    expect(system?.items.map((i) => i.text)).toEqual(
      expect.arrayContaining(['Queues', 'Rate limits', 'Users', 'License']),
    )
  })

  it('shows only Your teams when no team is selected', () => {
    const groups = settingsNavGroups({
      teamId: null,
      teamName: null,
      isSysadmin: false,
    })
    const team = groups.find((g) => g.key === 'team')
    expect(team?.items).toEqual([
      expect.objectContaining({ text: 'Your teams', to: '/settings/teams' }),
    ])
    expect(groups.some((g) => g.key === 'system')).toBe(false)
  })
})

describe('settingsItemActive', () => {
  it('treats legacy worker-settings as Queues', () => {
    const queues = {
      text: 'Queues',
      icon: undefined as never,
      to: '/settings/account/queues',
      also: ['/settings/account/development/worker-settings'],
    }
    expect(settingsItemActive('/settings/account/development/worker-settings', queues)).toBe(true)
    expect(settingsItemActive('/settings/account/queues', queues)).toBe(true)
    expect(settingsItemActive('/settings/account/limits', queues)).toBe(false)
  })

  it('does not match General when a longer team path is open', () => {
    const general = {
      text: 'General',
      icon: undefined as never,
      to: '/settings/teams/team-1',
      exact: true,
    }
    expect(settingsItemActive('/settings/teams/team-1', general)).toBe(true)
    expect(settingsItemActive('/settings/teams/team-1/users', general)).toBe(false)
    expect(settingsItemActive('/settings/teams/team-1/ocr', general)).toBe(false)
  })
})