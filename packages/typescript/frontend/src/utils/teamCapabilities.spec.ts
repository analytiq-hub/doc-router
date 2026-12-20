import { describe, expect, it } from 'vitest';
import {
  CAP_CONFIG_READ,
  CAP_CONFIG_WRITE,
  CAP_DOCUMENTS_READ,
  CAP_DOCUMENTS_WRITE,
  CAP_TEAM_ADMIN,
  CAP_RUNS_EXECUTE,
  hasTeamCapability,
} from './teamCapabilities';

describe('hasTeamCapability', () => {
  it('returns false for null, undefined, or empty capabilities', () => {
    expect(hasTeamCapability(null, CAP_CONFIG_WRITE)).toBe(false);
    expect(hasTeamCapability(undefined, CAP_CONFIG_WRITE)).toBe(false);
    expect(hasTeamCapability([], CAP_CONFIG_WRITE)).toBe(false);
  });

  it('matches exact capability strings', () => {
    const viewerLike = [CAP_DOCUMENTS_READ, CAP_CONFIG_READ];
    expect(hasTeamCapability(viewerLike, CAP_DOCUMENTS_READ)).toBe(true);
    expect(hasTeamCapability(viewerLike, CAP_CONFIG_READ)).toBe(true);
    expect(hasTeamCapability(viewerLike, CAP_DOCUMENTS_WRITE)).toBe(false);
    expect(hasTeamCapability(viewerLike, CAP_CONFIG_WRITE)).toBe(false);
    expect(hasTeamCapability(viewerLike, CAP_RUNS_EXECUTE)).toBe(false);
    expect(hasTeamCapability(viewerLike, CAP_TEAM_ADMIN)).toBe(false);
  });

  it('reflects operator union (read + documents.write + runs.execute)', () => {
    const operatorLike = [
      CAP_DOCUMENTS_READ,
      CAP_CONFIG_READ,
      CAP_DOCUMENTS_WRITE,
      CAP_RUNS_EXECUTE,
    ];
    expect(hasTeamCapability(operatorLike, CAP_DOCUMENTS_WRITE)).toBe(true);
    expect(hasTeamCapability(operatorLike, CAP_RUNS_EXECUTE)).toBe(true);
    expect(hasTeamCapability(operatorLike, CAP_CONFIG_WRITE)).toBe(false);
  });

  it('reflects builder including config.write', () => {
    const builderLike = [
      CAP_DOCUMENTS_READ,
      CAP_CONFIG_READ,
      CAP_DOCUMENTS_WRITE,
      CAP_RUNS_EXECUTE,
      CAP_CONFIG_WRITE,
    ];
    expect(hasTeamCapability(builderLike, CAP_CONFIG_WRITE)).toBe(true);
    expect(hasTeamCapability(builderLike, CAP_TEAM_ADMIN)).toBe(false);
  });
});
