import { useTeamAllTags } from '@/api/teamQueries'
import { ErrorAlert } from '@/components/ErrorAlert'
import { TagCheckboxList } from '@/components/TagCheckboxList'
import { Skeleton } from '@/components/ui/skeleton'

/** The team's tags as a checklist; `value` holds the chosen tag ids. */
export function TagPicker({
  teamId,
  value,
  onChange,
}: {
  teamId: string
  value: string[]
  onChange: (tagIds: string[]) => void
}) {
  const tags = useTeamAllTags(teamId)
  if (tags.isPending) return <Skeleton className="h-20 w-full" />
  if (tags.error) return <ErrorAlert error={tags.error} />
  return (
    <TagCheckboxList
      tags={tags.data ?? []}
      selectedIds={value}
      onChange={onChange}
      emptyLabel="No tags yet. Create them under Tags."
    />
  )
}
