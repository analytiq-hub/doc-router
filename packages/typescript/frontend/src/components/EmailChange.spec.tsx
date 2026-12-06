/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/** Changing your own email (Phase 1a): the profile's "Change email" dialog and the page opened
 * from the confirmation email. */

const api = {
  getUser: vi.fn(),
  requestEmailChange: vi.fn(),
  confirmEmailChange: vi.fn(),
}
vi.mock('@/utils/api', async () => {
  // The real getApiErrorMsg: the dialog shows errors through it (a string error once rendered as
  // "An unexpected error occurred").
  const actual = await vi.importActual<typeof import('@/utils/api')>('@/utils/api')
  return {
    DocRouterAccountApi: class {
      getUser = (...a: unknown[]) => api.getUser(...a)
      requestEmailChange = (...a: unknown[]) => api.requestEmailChange(...a)
      confirmEmailChange = (...a: unknown[]) => api.confirmEmailChange(...a)
    },
    getApiErrorMsg: actual.getApiErrorMsg,
  }
})
const refreshSession = vi.fn()
const sessionState = { userId: 'u1' }
vi.mock('@/contexts/AppSessionContext', () => ({
  useAppSession: () => ({
    session: { user: { id: sessionState.userId, email: 'admin', isSysadmin: true }, expires: '' },
    status: 'authenticated',
    refreshSession,
  }),
}))
vi.mock('@/utils/signOut', () => ({ signOut: vi.fn() }))
const toastSuccess = vi.fn()
vi.mock('sonner', () => ({ toast: { success: (...a: unknown[]) => toastSuccess(...a), error: vi.fn() } }))

import UserEdit from '@/components/UserEdit'
import { ConfirmEmailChangePage } from '@/vite/pages/ConfirmEmailChange'

const USER = { id: 'u1', email: 'admin', name: 'Admin', is_sysadmin: true, email_verified: true, has_password: true }

function renderProfile(userId = 'u1') {
  return render(
    <MemoryRouter>
      <UserEdit userId={userId} />
    </MemoryRouter>,
  )
}

async function openAndSubmit(email: string, password = 'current-pw') {
  fireEvent.click(await screen.findByRole('button', { name: 'Change email' }))
  fireEvent.change(screen.getByLabelText('New email'), { target: { value: email } })
  fireEvent.change(screen.getByLabelText('Current password'), { target: { value: password } })
  const buttons = screen.getAllByRole('button', { name: 'Change email' })
  fireEvent.click(buttons[buttons.length - 1]) // the dialog's submit button
}

describe('Change email in the profile', () => {
  afterEach(() => cleanup())
  beforeEach(() => {
    vi.clearAllMocks()
    sessionState.userId = 'u1'
    api.getUser.mockResolvedValue(USER)
  })

  it('applies at once when email is not configured', async () => {
    api.requestEmailChange.mockResolvedValue({ status: 'changed', email: 'real@example.com' })
    renderProfile()
    await openAndSubmit('real@example.com')
    await waitFor(() => expect(api.requestEmailChange).toHaveBeenCalledWith('real@example.com', 'current-pw'))
    await waitFor(() => expect((screen.getByLabelText('Email') as HTMLInputElement).value).toBe('real@example.com'))
    expect(refreshSession).toHaveBeenCalled()
  })

  it('keeps the old address while the confirmation is pending', async () => {
    api.requestEmailChange.mockResolvedValue({ status: 'pending', email: 'admin', pending_email: 'real@example.com' })
    renderProfile()
    await openAndSubmit('real@example.com')
    await waitFor(() => expect(toastSuccess).toHaveBeenCalled())
    expect(String(toastSuccess.mock.calls[0][0])).toContain('confirmation link to real@example.com')
    expect((screen.getByLabelText('Email') as HTMLInputElement).value).toBe('admin')
  })

  it('shows the server error in the dialog', async () => {
    api.requestEmailChange.mockRejectedValue(new Error('The current password is wrong'))
    renderProfile()
    await openAndSubmit('real@example.com', 'wrong')
    expect(await screen.findByText('The current password is wrong')).toBeTruthy()
  })

  it('shows why an address already in use is refused (not a generic error)', async () => {
    api.requestEmailChange.mockRejectedValue(new Error('Another account already uses that email address'))
    renderProfile()
    await openAndSubmit('taken@example.com')
    expect(await screen.findByText('Another account already uses that email address')).toBeTruthy()
    expect(screen.queryByText(/unexpected error/)).toBeNull()
  })

  it('is not offered when an admin edits someone else', async () => {
    api.getUser.mockResolvedValue({ ...USER, id: 'u2', email: 'other@example.com' })
    renderProfile('u2')
    await screen.findByDisplayValue('other@example.com')
    expect(screen.queryByRole('button', { name: 'Change email' })).toBeNull()
  })
})

describe('Confirm email change page', () => {
  afterEach(() => cleanup())
  beforeEach(() => vi.clearAllMocks())

  const renderAt = (path: string) =>
    render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/auth/confirm-email-change" element={<ConfirmEmailChangePage />} />
        </Routes>
      </MemoryRouter>,
    )

  it('confirms once with the token and refreshes the session', async () => {
    api.confirmEmailChange.mockResolvedValue({ status: 'changed', email: 'real@example.com' })
    renderAt('/auth/confirm-email-change?token=emc_abc')
    expect(await screen.findByText(/Your email address is now real@example.com/)).toBeTruthy()
    expect(api.confirmEmailChange).toHaveBeenCalledTimes(1)
    expect(api.confirmEmailChange).toHaveBeenCalledWith('emc_abc')
    expect(refreshSession).toHaveBeenCalled()
  })

  it('shows why a link does not work', async () => {
    api.confirmEmailChange.mockRejectedValue(new Error('This confirmation link has expired; request the change again'))
    renderAt('/auth/confirm-email-change?token=emc_old')
    expect(await screen.findByText(/has expired/)).toBeTruthy()
  })

  it('handles a link without a token', async () => {
    renderAt('/auth/confirm-email-change')
    expect(await screen.findByText(/missing its token/)).toBeTruthy()
    expect(api.confirmEmailChange).not.toHaveBeenCalled()
  })
})
