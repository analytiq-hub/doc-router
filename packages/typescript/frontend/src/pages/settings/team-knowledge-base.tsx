'use client';

import { useKbTeam } from '@/api/kbQueries';
import { ErrorAlert } from '@/components/ErrorAlert';
import { SettingsPageHeader } from '@/components/SettingsPageHeader';
import { KeptTagsCard } from '@/components/teamSettings/KeptTagsCard';
import { KnowledgeBaseSettingsForm } from '@/components/teamSettings/KnowledgeBaseSettings';
import { Skeleton } from '@/components/ui/skeleton';
import { useAppSession } from '@/contexts/AppSessionContext';
import { useTeamCapability } from '@/hooks/useTeamPermissions';
import { isSysAdmin } from '@/utils/roles';
import { CAP_TEAM_ADMIN } from '@/utils/teamCapabilities';
import { useRouteParams } from '@/utils/useRouteParams';

interface Props {
  params: Promise<{ teamId: string }>;
}

/** The team's knowledge base settings and its kept tags (team admins). */
export default function TeamKnowledgeBaseSettingsPage(props: Props) {
  const { teamId } = useRouteParams(props);
  const { session } = useAppSession();
  const admin = useTeamCapability(teamId, CAP_TEAM_ADMIN);
  const team = useKbTeam(teamId);
  const allowed = admin.hasCapability || isSysAdmin(session);

  let body;
  if (admin.loading || team.isPending) body = <Skeleton className="h-64 w-full" />;
  else if (!allowed)
    body = (
      <p className="text-sm text-muted-foreground">
        Only team admins and system admins can change the knowledge base settings.
      </p>
    );
  else if (team.error || !team.data) body = <ErrorAlert error={team.error ?? 'Team not found'} />;
  else
    body = (
      <>
        <KnowledgeBaseSettingsForm team={team.data} />
        <KeptTagsCard team={team.data} />
      </>
    );

  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <SettingsPageHeader
        title="Knowledge base"
        subtitle="How this team's documents are made searchable by meaning and by words."
      />
      {body}
    </div>
  );
}
