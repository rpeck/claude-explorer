/**
 * One page of steps (issue #46, GET /{uuid}/steps): an agent's own calls, or
 * the session's when `agentId` is null. The key holds the agent id (models.md
 * §5) and the page. No cursor = the last page (`from=end`).
 */
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { queryKeys } from '@/lib/queryClient'

export function useSteps(uuid: string | null, agentId: string | null, cursor: string | null = null, enabled = true) {
  const id = uuid ?? ''
  const page = { cursor, from: cursor ? null : ('end' as const) }
  return useQuery({
    queryKey: queryKeys.conversations.steps(id, agentId, page),
    queryFn: ({ signal }) => api.getSteps(id, { agentId, ...page }, signal),
    enabled: enabled && id !== '',
  })
}
