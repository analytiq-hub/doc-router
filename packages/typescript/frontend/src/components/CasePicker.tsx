import { useQuery } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { useState } from 'react'

import { kbKeys } from '@/api/kbQueries'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { useDebounced } from '@/lib/useDebounced'
import { cn } from '@/lib/utils'
import { DocRouterTeamApi } from '@/utils/api'
import { caseDisplayName } from '@/utils/caseDisplayName'

/** A chosen case. */
export interface CaseChoice {
  id: string
  name: string
}

/**
 * Choose a case by name: the cases whose names contain what is typed. Names may repeat, so each case
 * shows its document count. Clearing it means no case.
 */
export function CasePicker({
  teamId,
  id,
  value,
  onChange,
  placeholder = 'No case',
  className,
}: {
  teamId: string
  id?: string
  value: CaseChoice | null
  onChange: (choice: CaseChoice | null) => void
  placeholder?: string
  className?: string
}) {
  const [input, setInput] = useState('')
  const [open, setOpen] = useState(false)
  const search = useDebounced(input.trim())
  const cases = useQuery({
    queryKey: kbKeys.cases(teamId, search),
    queryFn: () => new DocRouterTeamApi(teamId).listCases({ caseIdSearch: search || undefined, limit: 20 }),
    enabled: open,
  })
  const found = cases.data?.cases ?? []

  if (value) {
    return (
      <div className={cn('flex h-9 items-center gap-2 rounded-lg border border-input px-3 text-sm', className)}>
        <span className="min-w-0 flex-1 truncate">{value.name}</span>
        <Button type="button" variant="ghost" size="icon-xs" aria-label="Clear the case" onClick={() => onChange(null)}>
          <X />
        </Button>
      </div>
    )
  }

  return (
    <div
      className={cn('relative', className)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false)
      }}
    >
      <Input
        id={id}
        value={input}
        placeholder={placeholder}
        autoComplete="off"
        role="combobox"
        aria-expanded={open}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setInput(e.target.value)
          setOpen(true)
        }}
        onKeyDown={(e) => e.key === 'Escape' && setOpen(false)}
      />
      {open ? (
        <ul
          role="listbox"
          className="absolute z-50 mt-1 max-h-64 w-full overflow-y-auto rounded-lg bg-popover p-1 text-sm text-popover-foreground shadow-md ring-1 ring-foreground/10"
        >
          {cases.isPending ? (
            <li className="flex items-center gap-2 px-2 py-1.5 text-muted-foreground">
              <Spinner className="size-4" /> Searching…
            </li>
          ) : found.length === 0 ? (
            <li className="px-2 py-1.5 text-muted-foreground">{search ? 'No case has this name' : 'No cases yet'}</li>
          ) : (
            found.map((item) => (
              <li key={item.case_id} role="option" aria-selected={false}>
                <button
                  type="button"
                  className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
                  onClick={() => {
                    onChange({ id: item.case_id, name: caseDisplayName(item) })
                    setInput('')
                    setOpen(false)
                  }}
                >
                  <span className="min-w-0 flex-1 truncate">{caseDisplayName(item)}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {item.document_count} document{item.document_count === 1 ? '' : 's'}
                  </span>
                </button>
              </li>
            ))
          )}
        </ul>
      ) : null}
    </div>
  )
}
