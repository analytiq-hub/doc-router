import { describe, expect, it } from 'vitest'

import { teamSwitchNavigation } from './teamSwitch'

describe('teamSwitchNavigation', () => {
  it('navigates to the new team dashboard from work pages and settings that are not about one team', () => {
    expect(teamSwitchNavigation('/teams/old/docs', '?tab=upload', 'new')).toEqual({
      type: 'navigate',
      path: '/teams/new/dashboard',
      replace: true,
    })
    expect(teamSwitchNavigation('/teams/old', '', 'new')).toEqual({
      type: 'navigate',
      path: '/teams/new/dashboard',
      replace: true,
    })
    expect(teamSwitchNavigation('/settings/user/profile', '?x=1', 'new')).toEqual({
      type: 'navigate',
      path: '/teams/new/dashboard',
      replace: true,
    })
    expect(teamSwitchNavigation('/feedback', '', 'new')).toEqual({
      type: 'navigate',
      path: '/teams/new/dashboard',
      replace: true,
    })
  })

  it('stays on the same team settings page', () => {
    expect(teamSwitchNavigation('/settings/teams/old', '', 'new')).toEqual({
      type: 'navigate',
      path: '/settings/teams/new',
      replace: true,
    })
    expect(teamSwitchNavigation('/settings/teams/old/subscription', '?tab=1', 'new')).toEqual({
      type: 'navigate',
      path: '/settings/teams/new/subscription?tab=1',
      replace: true,
    })
    expect(teamSwitchNavigation('/settings/teams/old/webhooks', '', 'new')).toEqual({
      type: 'navigate',
      path: '/settings/teams/new/webhooks',
      replace: true,
    })
    expect(teamSwitchNavigation('/settings/teams/old/users', '', 'new')).toEqual({
      type: 'navigate',
      path: '/settings/teams/new/users',
      replace: true,
    })
    expect(teamSwitchNavigation('/settings/teams/old/ocr', '?tab=1', 'new')).toEqual({
      type: 'navigate',
      path: '/settings/teams/new/ocr?tab=1',
      replace: true,
    })
  })
})
