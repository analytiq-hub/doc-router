/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { RequireAuth } from '@/vite/RequireAuth';
import { ChangePasswordPage } from '@/vite/pages/ChangePassword';

/** Phase 1b: an account on its bootstrap password must set a new one before using the app. */

const useAppSessionMock = vi.fn();
const refreshSessionMock = vi.fn();
vi.mock('@/contexts/AppSessionContext', () => ({
  useAppSession: () => useAppSessionMock(),
}));

const updateUserMock = vi.fn();
vi.mock('@/utils/api', () => ({
  DocRouterAccountApi: class {
    updateUser = (...args: unknown[]) => updateUserMock(...args);
  },
  getApiErrorMsg: (e: unknown) => (e instanceof Error ? e.message : String(e)),
}));
vi.mock('@/utils/backendAuth', () => ({ signOutClient: vi.fn() }));
vi.mock('@/config/branding', () => ({ appName: 'DocRouter' }));

function session(passwordChangeRequired: boolean) {
  return {
    session: {
      user: { id: 'u1', email: 'admin', isSysadmin: true, passwordChangeRequired },
      expires: '',
    },
    status: 'authenticated' as const,
    refreshSession: refreshSessionMock,
  };
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/auth/change-password" element={<ChangePasswordPage />} />
        <Route element={<RequireAuth />}>
          <Route path="/dashboard" element={<div>dashboard page</div>} />
          <Route path="/settings" element={<div>settings page</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe('bootstrap password change', () => {
  afterEach(() => cleanup());

  beforeEach(() => {
    useAppSessionMock.mockReset();
    refreshSessionMock.mockReset();
    updateUserMock.mockReset();
  });

  it('sends a flagged session from any app route to the change-password page', async () => {
    useAppSessionMock.mockReturnValue(session(true));
    renderAt('/settings');
    expect(await screen.findByText('Set a new password')).toBeTruthy();
    expect(screen.queryByText('settings page')).toBeNull();
  });

  it('lets an unflagged session through', async () => {
    useAppSessionMock.mockReturnValue(session(false));
    renderAt('/dashboard');
    expect(await screen.findByText('dashboard page')).toBeTruthy();
  });

  it('leaves the change-password page when the flag is not set', async () => {
    useAppSessionMock.mockReturnValue(session(false));
    renderAt('/auth/change-password?from=%2Fsettings');
    expect(await screen.findByText('settings page')).toBeTruthy();
  });

  it('validates locally before calling the API', async () => {
    useAppSessionMock.mockReturnValue(session(true));
    renderAt('/auth/change-password');
    fireEvent.change(screen.getByLabelText('Initial password'), { target: { value: 'i-0123' } });
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'short' } });
    fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: 'short' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set password and continue' }));
    expect(await screen.findByText(/at least 8 characters/)).toBeTruthy();
    expect(updateUserMock).not.toHaveBeenCalled();
  });

  it('sends the current and new password, refreshes the session and returns', async () => {
    const state = session(true);
    useAppSessionMock.mockImplementation(() => state);
    updateUserMock.mockResolvedValue({});
    refreshSessionMock.mockImplementation(async () => {
      state.session.user.passwordChangeRequired = false;
    });
    renderAt('/auth/change-password?from=%2Fdashboard');
    fireEvent.change(screen.getByLabelText('Initial password'), { target: { value: 'i-0123456789abcdef0' } });
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'a-much-better-password' } });
    fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: 'a-much-better-password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set password and continue' }));
    await waitFor(() =>
      expect(updateUserMock).toHaveBeenCalledWith('u1', {
        password: 'a-much-better-password',
        current_password: 'i-0123456789abcdef0',
      }),
    );
    expect(refreshSessionMock).toHaveBeenCalled();
    expect(await screen.findByText('dashboard page')).toBeTruthy();
  });

  it('shows the server error and stays on the page', async () => {
    useAppSessionMock.mockReturnValue(session(true));
    updateUserMock.mockRejectedValue(new Error('The current password is wrong'));
    renderAt('/auth/change-password');
    fireEvent.change(screen.getByLabelText('Initial password'), { target: { value: 'nope' } });
    fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'a-much-better-password' } });
    fireEvent.change(screen.getByLabelText('Confirm new password'), { target: { value: 'a-much-better-password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set password and continue' }));
    expect(await screen.findByText('The current password is wrong')).toBeTruthy();
    expect(screen.getByText('Set a new password')).toBeTruthy();
  });
});
