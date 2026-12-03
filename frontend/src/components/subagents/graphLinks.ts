/** Links into the subagent graph (issue #46): the breadcrumb and the invocation header share them. */
import type { SubagentEdge, SubagentGraph } from '@/lib/types'

const TOPOLOGY = new Set(['spawned', 'member'])

/** The page of a graph node (or of the root), opened at the call `toolUseId` when given; null for a workflow run. */
export function nodeHref(graph: SubagentGraph, id: string, toolUseId?: string | null): string | null {
  const node = graph.agents.find((a) => a.id === id)
  if (!node && id !== graph.session_uuid) return null
  const session = node ? node.locator.session_uuid : id
  const agent = node?.locator.agent_id
  const path = `/conversations/${encodeURIComponent(session)}${agent ? `/agents/${encodeURIComponent(agent)}` : ''}`
  return toolUseId ? `${path}?tool=${encodeURIComponent(toolUseId)}` : path
}

/** The topology edges from the top ancestor down to `nodeId`. */
export function ancestry(graph: SubagentGraph, nodeId: string): SubagentEdge[] {
  const parentEdge = new Map<string, SubagentEdge>()
  for (const e of graph.edges) if (TOPOLOGY.has(e.kind)) parentEdge.set(e.target, e)
  const chain: SubagentEdge[] = []
  const seen = new Set([nodeId])
  for (let e = parentEdge.get(nodeId); e && !seen.has(e.source); e = parentEdge.get(e.source)) {
    seen.add(e.source)
    chain.unshift(e)
  }
  return chain
}
