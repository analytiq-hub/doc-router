/** Team capability names (phase 3) — aligned with backend `analytiq_data.team_permissions`. */

export const CAP_DOCUMENTS_READ = 'documents.read';
export const CAP_DOCUMENTS_WRITE = 'documents.write';
export const CAP_RUNS_EXECUTE = 'runs.execute';
export const CAP_CONFIG_READ = 'config.read';
export const CAP_CONFIG_WRITE = 'config.write';
export const CAP_TEAM_ADMIN = 'team.admin';

/** Shown on config library list pages when the user has config.read but not config.write. */
export const CONFIG_WRITE_VIEW_ONLY_HINT =
  'View-only access: contact a team Builder or Admin to create or edit.';

export type TeamCapability =
  | typeof CAP_DOCUMENTS_READ
  | typeof CAP_DOCUMENTS_WRITE
  | typeof CAP_RUNS_EXECUTE
  | typeof CAP_CONFIG_READ
  | typeof CAP_CONFIG_WRITE
  | typeof CAP_TEAM_ADMIN;

export function hasTeamCapability(
  capabilities: readonly string[] | null | undefined,
  capability: TeamCapability,
): boolean {
  return (capabilities ?? []).includes(capability);
}
