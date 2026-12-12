/**
 * The subagent graph of a session (issue #46, GET /{uuid}/subagents).
 *
 * With `resolve`, the call names a node whose ancestry the breadcrumb and a
 * focus need. Its answer also goes into the plain graph of the session, so
 * the Tree, the Graph, and the breadcrumb read one copy (audit §1.3). An
 * answer adds to that copy: it keeps the links that an earlier one gave
 * (addKnown). Both keys sit under the session's detail key, so a fetch's
 * invalidation refreshes them.
 */
import { replaceEqualDeep, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { queryKeys } from '@/lib/queryClient'
import type { SubagentGraph } from '@/lib/types'
import { addKnown } from '@/components/subagents/agentTreeModel'

export function useSubagentGraph(uuid: string | null, resolve?: string | null) {
  const qc = useQueryClient()
  const id = uuid ?? ''
  return useQuery({
    queryKey: resolve ? queryKeys.conversations.subagentsResolve(id, resolve) : queryKeys.conversations.subagents(id),
    queryFn: async ({ signal }) => {
      const answer = await api.getSubagentGraph(id, resolve, signal)
      if (!resolve) return answer
      const plain = queryKeys.conversations.subagents(id)
      return qc.setQueryData<SubagentGraph>(plain, (known) => addKnown(answer, known, true)) ?? answer
    },
    // Add to the copy at the moment it is stored, not in queryFn: a focus sends the plain request
    // and the `resolve` one together, and the later store would undo the earlier one's links.
    structuralSharing: resolve
      ? true
      : (known, answer) => replaceEqualDeep(known, addKnown(answer as SubagentGraph, known as SubagentGraph | undefined, false)),
    enabled: uuid !== null && uuid !== '',
  })
}
