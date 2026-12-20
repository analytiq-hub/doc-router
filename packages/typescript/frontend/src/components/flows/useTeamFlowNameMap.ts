import { useEffect, useState } from 'react';
import type { DocRouterTeamApi } from '@/utils/api';

/** Loads all team flow ids → display names (paginated). Used for canvas subtitles. */
export function useTeamFlowNameMap(flowTeamApi: DocRouterTeamApi | null | undefined): Record<string, string> {
  const [flowNameById, setFlowNameById] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!flowTeamApi) {
      setFlowNameById({});
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const map: Record<string, string> = {};
        let offset = 0;
        const limit = 200;
        for (;;) {
          const res = await flowTeamApi.listFlows({ limit, offset });
          for (const row of res.items) {
            const fid = row.flow?.flow_id ?? '';
            if (!fid) continue;
            map[fid] = row.flow?.name?.trim() || fid;
          }
          offset += res.items.length;
          if (res.items.length === 0 || offset >= res.total) break;
        }
        if (!cancelled) setFlowNameById(map);
      } catch {
        if (!cancelled) setFlowNameById({});
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [flowTeamApi]);

  return flowNameById;
}
