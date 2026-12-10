/**
 * The Tree's structure and words from a SubagentGraph (issue #46 P1-18; plan
 * §3, old plan step 1.6; words from PLANS/contracts/46-phase1/ui-words.md §2
 * and §3). Pure, so AgentTree and its tests share one rule set.
 *
 * - Nesting comes from the edges: topology (`spawned`, `member`, and a
 *   WorkflowNode's `agent_ids`) first, then `forked` and `continued`, so a
 *   fork or a continuation sits under the conversation it came from.
 *   `messaged` edges place nothing.
 * - Internal runs go only to "Internal runs (N)" (IR2), never to Unlinked.
 * - A node or a workflow with no placed parent goes to "Unlinked".
 * - A link that would close a cycle is dropped, so every key shows once.
 * - A node with two topology parents, a self-link, or a topology parent
 *   chain that runs in a cycle gets no topology link (models.md §4.9), so it
 *   goes to "Unlinked" in both views. Its own children stay under it.
 */
import type { InvocationUsage, SubagentEdge, SubagentGraph, SubagentNode, WorkflowNode } from '@/lib/types'
import { usageParts } from '@/components/message/blocks/agentFormat'

export const UNLINKED = 'group:unlinked'
/** The edges that place a node (the layout's only input); the others draw on top. */
export const TOPOLOGY: ReadonlySet<string> = new Set(['spawned', 'member'])
export const INTERNAL = 'group:internal'

export type TreeEntry =
  | { type: 'root'; key: string }
  | { type: 'node'; key: string; node: SubagentNode }
  | { type: 'workflow'; key: string; workflow: WorkflowNode }
  | { type: 'group'; key: typeof UNLINKED | typeof INTERNAL; count: number }

export interface TreeModel {
  root: string
  entries: Map<string, TreeEntry>
  children: Map<string, string[]>
  parent: Map<string, string>
  /** The groups that have members, in display order. */
  groups: string[]
  /** Every node is an internal run: "Internal runs (N)" starts open. */
  internalOnly: boolean
}

export function buildTreeModel(graph: SubagentGraph): TreeModel {
  const root = graph.session_uuid
  const entries = new Map<string, TreeEntry>([[root, { type: 'root', key: root }]])
  for (const w of graph.workflows) entries.set(w.run_id, { type: 'workflow', key: w.run_id, workflow: w })
  for (const n of graph.agents) if (n.id !== root) entries.set(n.id, { type: 'node', key: n.id, node: n })
  const children = new Map<string, string[]>()
  const parent = new Map<string, string>()
  const isInternal = (key: string) => {
    const e = entries.get(key)
    return e?.type === 'node' && e.node.kind === 'internal'
  }
  const reaches = (from: string, to: string) => {
    for (let k: string | undefined = from; k !== undefined; k = parent.get(k)) if (k === to) return true
    return false
  }
  const add = (from: string, to: string) => {
    parent.set(to, from)
    children.set(from, [...(children.get(from) ?? []), to])
  }
  const link = (from: string, to: string) => {
    if (to === root || parent.has(to) || !entries.has(from) || !entries.has(to) || isInternal(to) || isInternal(from)) return
    if (!reaches(from, to)) add(from, to)
  }
  const topoParents = new Map<string, Set<string>>()
  const topo: [string, string][] = []
  for (const e of graph.edges) if (TOPOLOGY.has(e.kind)) topo.push([e.source, e.target])
  for (const w of graph.workflows) for (const id of w.agent_ids) topo.push([w.run_id, id])
  for (const [from, to] of topo) topoParents.set(to, (topoParents.get(to) ?? new Set()).add(from))
  // One parent each, then the nodes whose parent chain runs in a cycle.
  const single = new Map<string, string>()
  for (const [from, to] of topo) if (from !== to && topoParents.get(to)?.size === 1) single.set(to, from)
  const inCycle = new Set<string>()
  for (const start of single.keys()) {
    const path: string[] = []
    const onPath = new Set<string>()
    for (let k: string | undefined = start; k !== undefined && !inCycle.has(k); k = single.get(k)) {
      if (onPath.has(k)) {
        for (const c of path.slice(path.indexOf(k))) inCycle.add(c)
        break
      }
      onPath.add(k)
      path.push(k)
    }
  }
  for (const [to, from] of single) if (!inCycle.has(to)) link(from, to)
  for (const e of graph.edges) if (e.kind === 'forked' || e.kind === 'continued') link(e.source, e.target)

  const internal: string[] = []
  const unlinked: string[] = []
  for (const [key, e] of entries) {
    if (e.type === 'root' || parent.has(key)) continue
    ;(isInternal(key) ? internal : unlinked).push(key)
  }
  const groups: string[] = []
  for (const [key, members] of [[UNLINKED, unlinked], [INTERNAL, internal]] as const) {
    if (members.length === 0) continue
    entries.set(key, { type: 'group', key, count: members.length })
    parent.set(key, root)
    for (const m of members) add(key, m)
    groups.push(key)
  }
  const internalOnly = graph.agents.length > 0 && graph.workflows.length === 0 && internal.length === graph.agents.length
  return { root, entries, children, parent, groups, internalOnly }
}

/**
 * The answer of a graph request, plus what the session's copy (`known`) has
 * and the answer lacks. Each `?resolve=` answer holds only the calls of the
 * transcripts that it read, so without this, opening one agent would undo the
 * links of another. The answer of a plain request places the nodes; after
 * that, a `?resolve=` answer moves none. The other sources answer every
 * request with the same graph.
 */
export function addKnown(answer: SubagentGraph, known: SubagentGraph | undefined, resolved: boolean): SubagentGraph {
  if (!known || answer.source !== 'CLAUDE_CODE') return answer
  const ids = new Set(answer.agents.map((n) => n.id))
  const old = new Map(known.agents.map((n) => [n.id, n]))
  const agents = answer.agents.map((n) => {
    const o = old.get(n.id)
    const more = o && (o.invocations.length > n.invocations.length || (o.evidence === 'complete' && n.evidence === 'partial'))
    return more ? o : n
  })
  // A ghost that only another agent's transcript names.
  agents.push(...known.agents.filter((n) => n.kind === 'ghost' && !ids.has(n.id)))
  const runs = new Map(known.workflows.map((w) => [w.run_id, w]))
  const workflows = answer.workflows.map((w) => (w.tool_use_id ? w : (runs.get(w.run_id) ?? w)))

  const place = new Map<string, SubagentEdge>() // one topology edge per node: the last one wins
  const drawn = new Map<string, SubagentEdge>()
  for (const e of (resolved ? [answer, known] : [known, answer]).flatMap((g) => g.edges)) {
    const prev = place.get(e.target)
    if (!TOPOLOGY.has(e.kind)) drawn.set([e.kind, e.source, e.target, e.tool_use_id].join(' '), e)
    else if (!(prev?.source === e.source && prev.tool_use_id && !e.tool_use_id)) place.set(e.target, e)
  }
  // The backend's order (agents by id, then the workflow runs), so the rows do not depend on the order of the answers.
  const isAgent = new Set(agents.filter((n) => n.kind !== 'workflow').map((n) => n.id))
  const rank = (e: SubagentEdge) => (isAgent.has(e.target) ? e.target : '~')
  const places = [...place.values()].sort((a, b) => (rank(a) < rank(b) ? -1 : rank(a) > rank(b) ? 1 : 0))
  return { ...answer, agents, workflows, edges: [...places, ...drawn.values()] }
}

/** A node or a workflow run can be the focus; the session and the groups cannot. */
export const isFocusable = (e: TreeEntry | undefined) => e?.type === 'node' || e?.type === 'workflow'

/** The top 3 tools of one transcript's own calls, by count, and whether there are more (G6). */
export function topTools(callsByTool: Record<string, number>): { top: [string, number][]; more: boolean } {
  const tools = Object.entries(callsByTool).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  return { top: tools.slice(0, 3), more: tools.length > 3 }
}

export interface TreeRow {
  key: string
  entry: TreeEntry
  depth: number
  hasChildren: boolean
  expanded: boolean
}

/**
 * The rows that show, depth first, from the anchor (the session or the
 * focused node). The groups belong to the session, so they show only when
 * the session is the anchor.
 */
export function visibleRows(
  model: TreeModel,
  anchor: string,
  isExpanded: (key: string) => boolean,
): TreeRow[] {
  const out: TreeRow[] = []
  const walk = (key: string, depth: number) => {
    const entry = model.entries.get(key)
    if (!entry) return
    const kids = model.children.get(key) ?? []
    const expanded = kids.length > 0 && isExpanded(key)
    out.push({ key, entry, depth, hasChildren: kids.length > 0, expanded })
    if (expanded) for (const k of kids) walk(k, depth + 1)
  }
  walk(anchor, 0)
  // A group's parent is the root (for the breadcrumb), but it shows as a
  // top-level row after the session's own subtree.
  if (anchor === model.root) for (const g of model.groups) walk(g, 0)
  return out
}

/** The anchor's ancestors, root first, for the focus breadcrumb. */
export function ancestorsOf(model: TreeModel, key: string): string[] {
  const out: string[] = []
  for (let k = model.parent.get(key); k !== undefined; k = model.parent.get(k)) out.unshift(k)
  return out
}

const KIND_WORDS: Record<string, string> = {
  agent: 'Agent',
  workflow: 'Workflow agent',
  fork: 'Fork',
  continued: 'Continued',
  ghost: 'Agent',
}
const INTERNAL_WORDS: Record<string, string> = { compact: 'Compaction', aside_question: 'Side question' }

/** The row's label and its detail text (ui-words §2). */
export function entryWords(entry: TreeEntry): { label: string; detail: string | null } {
  switch (entry.type) {
    case 'root':
      return { label: 'Session', detail: null }
    case 'group':
      return { label: entry.key === UNLINKED ? 'Unlinked' : `Internal runs (${entry.count})`, detail: null }
    case 'workflow':
      return { label: entry.workflow.name ? `Workflow: ${entry.workflow.name}` : 'Workflow', detail: entry.workflow.summary }
    case 'node': {
      const n = entry.node
      if (n.kind === 'internal') return { label: INTERNAL_WORDS[n.internal_kind ?? ''] ?? n.id, detail: null }
      const parts = [n.agent_type, n.description ?? n.title].filter(Boolean)
      return { label: KIND_WORDS[n.kind] ?? n.kind, detail: parts.length ? parts.join(' · ') : n.id }
    }
  }
}

/**
 * A node's outcome (its latest invocation) and usage, summed over the
 * invocations that report it. An unknown counter is "—" (ui-words §3).
 */
export function nodeFacts(node: SubagentNode): { outcome: string | null; usage: string[] | null; coverage: string | null } {
  const inv = node.invocations
  const outcome = inv.length ? inv[inv.length - 1].outcome : null
  if (node.kind !== 'agent' && node.kind !== 'workflow' && node.kind !== 'ghost') return { outcome, usage: null, coverage: null }
  const reported = inv.flatMap((i) => (i.usage ? [i.usage] : []))
  const sum = (f: 'total_tokens' | 'tool_uses' | 'duration_ms') => {
    const vs = reported.map((u) => u[f]).filter((v): v is number => v != null)
    return vs.length ? vs.reduce((a, b) => a + b, 0) : null
  }
  const usage: InvocationUsage | null = reported.length
    ? { total_tokens: sum('total_tokens'), tool_uses: sum('tool_uses'), duration_ms: sum('duration_ms'), source: null }
    : null
  const coverage = inv.length > 1 && reported.length < inv.length ? `${reported.length} of ${inv.length} invocations report usage` : null
  return { outcome, usage: usageParts(usage), coverage }
}

/** The agent route (`agent_id` set) or the conversation that opens a node. */
export function nodeHref(node: SubagentNode): string {
  const { session_uuid: s, agent_id: a, message_uuid: m } = node.locator
  const path = a ? `/conversations/${s}/agents/${encodeURIComponent(a)}` : `/conversations/${s}`
  return m ? `${path}?m=${encodeURIComponent(m)}` : path
}
