/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CAP_CONFIG_WRITE } from '@/utils/teamCapabilities';

const useTeamCapabilityMock = vi.fn();
vi.mock('@/hooks/useTeamPermissions', () => ({
  useTeamCapability: (...args: unknown[]) => useTeamCapabilityMock(...args),
}));

const useAppSessionMock = vi.fn();
vi.mock('@/contexts/AppSessionContext', () => ({
  useAppSession: () => useAppSessionMock(),
}));

import { TeamCapabilityGate } from './TeamCapabilityGate';

describe('TeamCapabilityGate', () => {
  beforeEach(() => {
    useTeamCapabilityMock.mockReset();
    useAppSessionMock.mockReturnValue({ session: null });
  });

  it('renders nothing while permissions are loading', () => {
    useTeamCapabilityMock.mockReturnValue({ hasCapability: false, loading: true });
    const { container } = render(
      <TeamCapabilityGate teamId="team-1" capability={CAP_CONFIG_WRITE}>
        <span>Secret</span>
      </TeamCapabilityGate>,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('renders children when the user has the capability', () => {
    useTeamCapabilityMock.mockReturnValue({ hasCapability: true, loading: false });
    render(
      <TeamCapabilityGate teamId="team-1" capability={CAP_CONFIG_WRITE}>
        <span>Allowed</span>
      </TeamCapabilityGate>,
    );
    expect(screen.getByText('Allowed')).toBeInTheDocument();
  });

  it('renders fallback when the user lacks the capability', () => {
    useTeamCapabilityMock.mockReturnValue({ hasCapability: false, loading: false });
    const { container } = render(
      <TeamCapabilityGate
        teamId="team-1"
        capability={CAP_CONFIG_WRITE}
        fallback={<span data-testid="gate-fallback">Denied</span>}
      >
        <span data-testid="gate-child">Builder only</span>
      </TeamCapabilityGate>,
    );
    expect(screen.getByTestId('gate-fallback')).toBeInTheDocument();
    expect(container.querySelector('[data-testid="gate-child"]')).toBeNull();
  });

  it('allows platform sysadmin when allowSysadmin is set', () => {
    useTeamCapabilityMock.mockReturnValue({ hasCapability: false, loading: false });
    useAppSessionMock.mockReturnValue({
      session: { user: { isSysadmin: true } },
    });
    render(
      <TeamCapabilityGate
        teamId="team-1"
        capability={CAP_CONFIG_WRITE}
        allowSysadmin
        fallback={<span>Denied</span>}
      >
        <span>Support view</span>
      </TeamCapabilityGate>,
    );
    expect(screen.getByText('Support view')).toBeInTheDocument();
  });
});
