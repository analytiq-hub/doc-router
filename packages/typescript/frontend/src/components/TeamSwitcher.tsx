'use client';

import { ChevronDownIcon } from 'lucide-react';
import { useTeam } from '@/contexts/TeamContext';
import { useAppSession } from '@/contexts/AppSessionContext';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Spinner } from '@/components/ui/spinner';
import { cn } from '@/lib/utils';

const typeBadgeVariant = {
  individual: 'secondary',
  business: 'default',
  enterprise: 'outline',
} as const;

export default function TeamSwitcher() {
  const { currentTeam, switchTeam, teams, isLoading } = useTeam();
  const { status } = useAppSession();

  if (status === 'loading' || isLoading || !teams) {
    return (
      <div className="mr-2 flex items-center gap-2 px-2 text-sm text-brand-foreground/90">
        <Spinner className="size-4 text-brand-foreground" />
        Loading…
      </div>
    );
  }

  if (!currentTeam || teams.length === 0) {
    return (
      <span className="mr-2 px-2 text-sm text-brand-foreground/90">No team available</span>
    );
  }

  if (teams.length === 1) {
    return (
      <span className="mr-2 max-w-48 truncate px-2 text-sm font-medium text-brand-foreground">
        {currentTeam.name}
      </span>
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="mr-2 max-w-56 bg-card text-foreground"
            aria-label="Switch team"
          />
        }
      >
        <span className="truncate">{currentTeam.name}</span>
        <ChevronDownIcon className="size-4 shrink-0 opacity-60" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-80 w-64">
        {teams.map((team) => (
          <DropdownMenuItem
            key={team.id}
            className="flex cursor-pointer items-center justify-between gap-2"
            onClick={() => switchTeam(team.id)}
          >
            <span className="truncate">{team.name}</span>
            <Badge
              variant={typeBadgeVariant[team.type] ?? 'secondary'}
              className={cn('shrink-0 text-xs capitalize')}
            >
              {team.type}
            </Badge>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
