import { type ReactNode, useState } from 'react'

import type { KbScope } from '@docrouter/sdk'

import { KnowledgeChat } from '@/components/KnowledgeChat'
import { KnowledgeSearch } from '@/components/KnowledgeSearch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

/** Search and Ask over one scope (or a knowledge base): the two ways to read it, side by side. The
 * conversation is kept in the browser under `storageKey`. A page may put its own tabs before them
 * (`before`, the first one open unless `defaultTab` says otherwise), or after them (`after`). */
export function ScopeTabs({
  teamId,
  scope,
  knowledgeBaseId,
  storageKey,
  canPrepare,
  before = [],
  after = [],
  defaultTab,
}: {
  teamId: string
  scope: KbScope | null
  knowledgeBaseId?: string
  storageKey: string
  canPrepare: boolean
  before?: { value: string; label: string; content: ReactNode }[]
  after?: { value: string; label: string; content: ReactNode }[]
  defaultTab?: string
}) {
  // Where the chat puts its New chat button: the right end of the tab strip.
  const [toolbar, setToolbar] = useState<HTMLElement | null>(null)
  return (
    <Tabs defaultValue={defaultTab ?? before[0]?.value ?? 'search'} className="gap-0 rounded-lg border bg-card">
      <div className="flex items-center justify-between border-b pr-3 pl-3">
        <TabsList variant="line" className="h-11" aria-label={before.length ? 'Sections' : 'Search or ask'}>
          {before.map((tab) => (
            <TabsTrigger key={tab.value} value={tab.value} className="flex-none px-4">
              {tab.label}
            </TabsTrigger>
          ))}
          <TabsTrigger value="search" className="flex-none px-4">Search</TabsTrigger>
          <TabsTrigger value="ask" className="flex-none px-4">Ask</TabsTrigger>
          {after.map((tab) => (
            <TabsTrigger key={tab.value} value={tab.value} className="flex-none px-4">
              {tab.label}
            </TabsTrigger>
          ))}
        </TabsList>
        <div ref={setToolbar} className="flex items-center" />
      </div>
      {before.map((tab) => (
        <TabsContent key={tab.value} value={tab.value} className="p-4">
          {tab.content}
        </TabsContent>
      ))}
      <TabsContent value="search" className="p-4">
        <KnowledgeSearch teamId={teamId} scope={scope} canPrepare={canPrepare} />
      </TabsContent>
      <TabsContent value="ask" className="p-4">
        <KnowledgeChat
          teamId={teamId}
          scope={knowledgeBaseId ? undefined : scope}
          knowledgeBaseId={knowledgeBaseId}
          storageKey={storageKey}
          toolbar={toolbar}
          disabled={scope === null && !knowledgeBaseId ? 'Choose what to ask about: tags, a case or a filter.' : undefined}
        />
      </TabsContent>
      {after.map((tab) => (
        <TabsContent key={tab.value} value={tab.value} className="p-4">
          {tab.content}
        </TabsContent>
      ))}
    </Tabs>
  )
}
