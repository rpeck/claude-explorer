/**
 * The subagent graph of a session (issue #46, GET /{uuid}/subagents).
 *
 * With `resolve`, the call names a node whose ancestry the breadcrumb needs,
 * and its answer also replaces the plain graph of the session, so the Tree,
 * the Graph, and the breadcrumb read one copy (audit §1.3). Both keys sit
 * under the session's detail key, so a fetch's invalidation refreshes them.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { queryKeys } from '@/lib/queryClient'

export function useSubagentGraph(uuid: string | null, resolve?: string | null) {
  const qc = useQueryClient()
  const id = uuid ?? ''
  return useQuery({
    queryKey: resolve ? queryKeys.conversations.subagentsResolve(id, resolve) : queryKeys.conversations.subagents(id),
    queryFn: async ({ signal }) => {
      const graph = await api.getSubagentGraph(id, resolve, signal)
      if (resolve) qc.setQueryData(queryKeys.conversations.subagents(id), graph)
      return graph
    },
    enabled: uuid !== null && uuid !== '',
  })
}
