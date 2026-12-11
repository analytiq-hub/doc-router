/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/** Phase 1a: email is optional. The sign-in page hides what needs email or unconfigured OAuth,
 * invitations that were not emailed show the link to share, and sysadmins manage SMTP. */

const api = {
  getAuthCapabilities: vi.fn(),
  createInvitation: vi.fn(),
  getEmailSettings: vi.fn(),
  updateSmtpSettings: vi.fn(),
  deleteSmtpSettings: vi.fn(),
  sendTestEmail: vi.fn(),
  listOrganizations: vi.fn().mockResolvedValue({ organizations: [] }),
}
vi.mock('@/utils/api', () => ({
  DocRouterAccountApi: class {
    getAuthCapabilities = (...a: unknown[]) => api.getAuthCapabilities(...a)
    createInvitation = (...a: unknown[]) => api.createInvitation(...a)
    getEmailSettings = (...a: unknown[]) => api.getEmailSettings(...a)
    updateSmtpSettings = (...a: unknown[]) => api.updateSmtpSettings(...a)
    deleteSmtpSettings = (...a: unknown[]) => api.deleteSmtpSettings(...a)
    sendTestEmail = (...a: unknown[]) => api.sendTestEmail(...a)
    listOrganizations = (...a: unknown[]) => api.listOrganizations(...a)
  },
  getApiErrorMsg: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}))
vi.mock('@/contexts/AppSessionContext', () => ({
  useAppSession: () => ({
    session: { user: { id: 'u1', email: 'admin@example.com', isSysadmin: true }, expires: '' },
    status: 'authenticated',
    refreshSession: vi.fn(),
  }),
}))
vi.mock('@/utils/backendAuth', () => ({
  loginWithPassword: vi.fn(),
  registerWithPassword: vi.fn(),
  oauthStartUrl: vi.fn(() => '#'),
}))
vi.mock('@/config/branding', () => ({ appName: 'DocRouter' }))
vi.mock('@/utils/clipboard', () => ({ copyToClipboard: vi.fn().mockResolvedValue(undefined) }))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import SigninPage from '@/pages/auth/signin'
import UserInviteModal from '@/components/UserInviteModal'
import EmailSettingsManager from '@/components/EmailSettingsManager'

const ALL_OFF = { email_enabled: false, registration_enabled: false, google: false, github: false }

describe('sign-in page and capabilities', () => {
  afterEach(() => cleanup())
  beforeEach(() => vi.clearAllMocks())

  const renderSignin = () =>
    render(
      <MemoryRouter>
        <SigninPage />
      </MemoryRouter>,
    )

  it('hides Register and OAuth buttons when email and providers are not configured', async () => {
    api.getAuthCapabilities.mockResolvedValue(ALL_OFF)
    renderSignin()
    await waitFor(() => expect(api.getAuthCapabilities).toHaveBeenCalled())
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeTruthy()
    expect(screen.queryByText("Don't have an account? Register")).toBeNull()
    expect(screen.queryByText('Sign in with Google')).toBeNull()
    expect(screen.queryByText('Sign in with GitHub')).toBeNull()
  })

  it('shows Register and only the configured provider', async () => {
    api.getAuthCapabilities.mockResolvedValue({ ...ALL_OFF, email_enabled: true, registration_enabled: true, google: true })
    renderSignin()
    expect(await screen.findByText("Don't have an account? Register")).toBeTruthy()
    expect(screen.getByText('Sign in with Google')).toBeTruthy()
    expect(screen.queryByText('Sign in with GitHub')).toBeNull()
  })

  it('falls back to showing everything when capabilities cannot be loaded', async () => {
    api.getAuthCapabilities.mockRejectedValue(new Error('network'))
    renderSignin()
    expect(await screen.findByText("Don't have an account? Register")).toBeTruthy()
    expect(screen.getByText('Sign in with Google')).toBeTruthy()
    expect(screen.getByText('Sign in with GitHub')).toBeTruthy()
  })

  it('explains the first sign-in on the AMI and pre-fills admin', async () => {
    api.getAuthCapabilities.mockResolvedValue({ ...ALL_OFF, deployment_mode: 'aws-marketplace', initial_admin_sign_in: true })
    renderSignin()
    expect(await screen.findByTestId('initial-admin-sign-in')).toBeTruthy()
    expect(screen.getByText(/EC2 instance ID/)).toBeTruthy()
    await waitFor(() => expect((document.getElementById('email') as HTMLInputElement).value).toBe('admin'))
  })

  it('shows no first sign-in hint once the admin password was changed', async () => {
    api.getAuthCapabilities.mockResolvedValue({ ...ALL_OFF, deployment_mode: 'aws-marketplace', initial_admin_sign_in: false })
    renderSignin()
    await waitFor(() => expect(api.getAuthCapabilities).toHaveBeenCalled())
    expect(screen.queryByTestId('initial-admin-sign-in')).toBeNull()
    expect((document.getElementById('email') as HTMLInputElement).value).toBe('')
  })
})

describe('invitation without email', () => {
  afterEach(() => cleanup())
  beforeEach(() => vi.clearAllMocks())

  const invite = async () => {
    const onInvited = vi.fn()
    const onClose = vi.fn()
    render(<UserInviteModal open onClose={onClose} onInvited={onInvited} />)
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }))
    return { onInvited, onClose }
  }

  it('shows the link to share when no email was sent', async () => {
    api.createInvitation.mockResolvedValue({
      id: 'i1', email: 'new@example.com', email_sent: false,
      invitation_url: 'http://localhost/auth/accept-invitation?token=inv_abc',
    })
    const { onInvited, onClose } = await invite()
    expect(await screen.findByText('Share the invitation link')).toBeTruthy()
    expect(screen.getByText('http://localhost/auth/accept-invitation?token=inv_abc')).toBeTruthy()
    expect(onClose).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(onInvited).toHaveBeenCalled()
    expect(onClose).toHaveBeenCalled()
  })

  it('closes as before when the invitation was emailed', async () => {
    api.createInvitation.mockResolvedValue({ id: 'i2', email: 'new@example.com', email_sent: true, invitation_url: 'x' })
    const { onInvited, onClose } = await invite()
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onInvited).toHaveBeenCalled()
    expect(screen.queryByText('Share the invitation link')).toBeNull()
  })
})

describe('Settings → Email', () => {
  afterEach(() => cleanup())
  beforeEach(() => vi.clearAllMocks())

  it('shows the transport, saves SMTP keeping the stored password, and sends a test', async () => {
    api.getEmailSettings.mockResolvedValue({
      transport: 'smtp',
      smtp: { host: 'smtp.example.com', port: 587, username: 'mailer', from_email: 'noreply@example.com', security: 'starttls', has_password: true },
    })
    api.updateSmtpSettings.mockImplementation(async (s: Record<string, unknown>) => ({
      transport: 'smtp',
      smtp: { ...s, has_password: true },
    }))
    api.sendTestEmail.mockResolvedValue({ message: 'Test email sent via smtp', transport: 'smtp' })

    render(<EmailSettingsManager />)
    expect(await screen.findByText('SMTP')).toBeTruthy()
    expect((screen.getByLabelText('Host') as HTMLInputElement).value).toBe('smtp.example.com')
    expect((screen.getByLabelText('Password') as HTMLInputElement).placeholder).toBe('Unchanged')

    fireEvent.change(screen.getByLabelText('Host'), { target: { value: 'smtp2.example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(api.updateSmtpSettings).toHaveBeenCalled())
    expect(api.updateSmtpSettings.mock.calls[0][0]).toMatchObject({ host: 'smtp2.example.com', port: 587, password: null })

    expect((screen.getByLabelText('To') as HTMLInputElement).value).toBe('admin@example.com')
    fireEvent.click(screen.getByRole('button', { name: 'Send test email' }))
    await waitFor(() => expect(api.sendTestEmail).toHaveBeenCalledWith('admin@example.com'))
  })

  it('explains the no-email mode and disables the test button', async () => {
    api.getEmailSettings.mockResolvedValue({ transport: 'none', smtp: null })
    render(<EmailSettingsManager />)
    expect(await screen.findByText('Not configured')).toBeTruthy()
    expect(screen.getByText(/self-registration is off and invitations are shared as links/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Send test email' }) as HTMLButtonElement).disabled).toBe(true)
  })
})
