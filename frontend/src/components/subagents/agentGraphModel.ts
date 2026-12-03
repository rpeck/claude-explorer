/**
 * The Graph's layout and limits (issue #46 P1-19; old plan step 1.6,
 * decisions R6, R18, S10, S16). Pure, so the Graph and its tests share it.
 *
 * - The layout (@dagrejs/dagre) gets only topology edges (`spawned`,
 *   `member`) that the Tree model placed; `forked`, `continued`, and
 *   `messaged` edges are drawn over the layout (a line between ranks, a
 *   curve within one), so they never move a node. An expanded group ("Unlinked", "Internal runs (N)") is a dagre
 *   cluster around its members (a parent, not an edge).
 * - The nodes are the Tree's visible rows (agentTreeModel), so both views
 *   share one rule set for placing, folding, and focus. A fork or a
 *   continuation sits under its source there; here it is a free node (no
 *   edge, never in a group frame), joined to its source by its drawn edge.
 *   Nodes enter dagre in one fixed order, so an annotation edge never moves
 *   a node.
 * - Call nodes (S10, S16): one scope's page, at most MAX_STEP_NODES. Each
 *   hangs from the scope node by an edge whose `minlen` is its rank + 1, so
 *   the calls of one batch share a rank and the next call takes the next
 *   rank. No edge joins two calls: the "recorded next" connectors are drawn,
 *   not laid out.
 */
import { Graph, layout } from '@dagrejs/dagre'
import type { Step, SubagentEdgeKind, SubagentGraph } from '@/lib/types'
import { outcomeWords } from '@/components/message/blocks/agentFormat'
import { entryWords, nodeFacts, TOPOLOGY, type TreeModel, type TreeRow } from './agentTreeModel'

/** R18: the Graph is the default view for this many agents or fewer; the Tree above. */
export const GRAPH_DEFAULT_MAX_AGENTS = 50
/** S16: the Graph never holds more call nodes than this (pages hold 50). */
export const MAX_STEP_NODES = 200

export const NODE_W = 220
export const NODE_H = 64
/** The height of an expanded group's heading, in the cluster's top margin. */
export const CLUSTER_HEAD = 22
export const STEP_W = 200
export const STEP_H = 28

export interface Point {
  x: number
  y: number
}

export interface LaidNode {
  key: string
  /** Top left. */
  x: number
  y: number
  width: number
  height: number
  /** An expanded group: a frame around its members, with a heading. */
  cluster: boolean
}

export interface LaidEdge {
  key: string
  kind: SubagentEdgeKind
  /** The SVG path. */
  d: string
  /** In the layout (topology), or drawn over it. */
  topology: boolean
}

export interface LaidStep {
  key: string
  step: Step
  rank: number
  /** Top left. */
  x: number
  y: number
}

export interface GraphLayout {
  width: number
  height: number
  nodes: LaidNode[]
  edges: LaidEdge[]
  steps: LaidStep[]
  /** "Recorded next" connectors between ranks of calls (SVG paths). */
  connectors: string[]
}

/** The call nodes of one scope: the scope's node key and its page in ranks (stepRanks). */
export interface StepScope {
  scope: string
  ranks: Step[][]
}

export const stepKey = (s: Step) => `step:${s.tool_use_id}:${s.position}`

/** The Graph's layout of the visible rows. */
export function layoutAgentGraph(graph: SubagentGraph, model: TreeModel, rows: TreeRow[], calls: StepScope | null = null): GraphLayout {
  const g = new Graph({ compound: true })
  g.setGraph({ rankdir: 'TB', nodesep: 24, ranksep: 48, marginx: 8, marginy: 8 })
  g.setDefaultEdgeLabel(() => ({}))
  const shown = new Set(rows.map((r) => r.key))
  const clusterOf = new Map<string, string>()
  for (const r of rows) {
    const p = model.parent.get(r.key)
    const kind = r.entry.type === 'node' ? r.entry.node.kind : null
    if (p !== undefined && shown.has(p) && model.entries.get(p)?.type === 'group' && kind !== 'fork' && kind !== 'continued') clusterOf.set(r.key, p)
  }
  const clusters = new Set(clusterOf.values())
  const order = new Map([...model.entries.keys()].map((k, i) => [k, i]))
  const byEntry = [...rows].sort((a, b) => (order.get(a.key) ?? 0) - (order.get(b.key) ?? 0))
  for (const r of byEntry) g.setNode(r.key, clusters.has(r.key) ? {} : { width: NODE_W, height: NODE_H })
  for (const [member, group] of clusterOf) g.setParent(member, group)
  // Only the topology links that the model placed: never an invalid, cyclic, or annotation edge. A
  // workflow's `agent_ids` place its agents as its `member` edges do.
  const topo: [string, string, SubagentEdgeKind][] = graph.edges.filter((e) => TOPOLOGY.has(e.kind)).map((e) => [e.source, e.target, e.kind])
  for (const w of graph.workflows) for (const id of w.agent_ids) topo.push([w.run_id, id, 'member'])
  for (const [from, to, kind] of topo) {
    if (!shown.has(to) || model.parent.get(to) !== from || !shown.has(from)) continue
    if (!g.hasEdge(from, to)) g.setEdge(from, to, { kind })
  }
  const stepRanksShown = calls && shown.has(calls.scope) ? calls.ranks : []
  stepRanksShown.forEach((rank, r) =>
    rank.forEach((st) => {
      g.setNode(stepKey(st), { width: STEP_W, height: STEP_H })
      g.setEdge(calls?.scope ?? '', stepKey(st), { kind: 'step', minlen: r + 1 })
    }),
  )
  layout(g)

  const nodes: LaidNode[] = rows.map((r) => {
    const n = g.node(r.key) as { x: number; y: number; width: number; height: number }
    return { key: r.key, x: n.x - n.width / 2, y: n.y - n.height / 2, width: n.width, height: n.height, cluster: clusters.has(r.key) }
  })
  const box = new Map(nodes.map((n) => [n.key, n]))
  const edges: LaidEdge[] = g.edges().filter((e) => (g.edge(e) as { kind: string }).kind !== 'step').map((e) => ({
    key: `${e.v}>${e.w}`,
    kind: (g.edge(e) as { kind: SubagentEdgeKind }).kind,
    d: ((g.edge(e) as { points?: Point[] }).points ?? []).map((p, i) => `${i ? 'L' : 'M'} ${p.x} ${p.y}`).join(' '),
    topology: true,
  }))
  for (const e of graph.edges) {
    const a = box.get(e.source)
    const b = box.get(e.target)
    if (TOPOLOGY.has(e.kind) || !a || !b || a === b) continue
    // Bottom to top between ranks; within one rank, a curve through the gap below it.
    const cx = (n: LaidNode) => n.x + n.width / 2
    let d: string
    if (a.y + a.height <= b.y) d = `M ${cx(a)} ${a.y + a.height} L ${cx(b)} ${b.y}`
    else if (b.y + b.height <= a.y) d = `M ${cx(a)} ${a.y} L ${cx(b)} ${b.y + b.height}`
    else {
      const y = Math.max(a.y + a.height, b.y + b.height)
      d = `M ${cx(a)} ${a.y + a.height} Q ${(cx(a) + cx(b)) / 2} ${y + 40} ${cx(b)} ${b.y + b.height}`
    }
    edges.push({ key: `${e.kind}:${e.source}>${e.target}`, kind: e.kind, d, topology: false })
  }
  const info = g.graph()
  const steps: LaidStep[] = stepRanksShown.flatMap((rank, r) =>
    rank.map((st) => {
      const n = g.node(stepKey(st)) as { x: number; y: number }
      return { key: stepKey(st), step: st, rank: r, x: n.x - STEP_W / 2, y: n.y - STEP_H / 2 }
    }),
  )
  // From the scope to the first rank, then from each rank to the next.
  const connectors: string[] = []
  const scopeBox = calls ? box.get(calls.scope) : undefined
  let from = scopeBox ? { x: scopeBox.x + scopeBox.width / 2, y: scopeBox.y + scopeBox.height } : null
  for (const rank of stepRanksShown) {
    const first = steps.find((x) => x.step === rank[0])
    if (!first) continue
    if (from) connectors.push(`M ${from.x} ${from.y} L ${first.x + STEP_W / 2} ${first.y}`)
    from = { x: first.x + STEP_W / 2, y: first.y + STEP_H }
  }
  return { width: Math.max(1, info.width ?? 0), height: Math.max(1, info.height ?? 0), nodes, edges, steps, connectors }
}

/**
 * One accessible name per node (G8): its words, its description, and its
 * outcome; the id is added only where two names would be the same.
 */
export function nodeAriaLabels(model: TreeModel, keys: string[]): Map<string, string> {
  const base = new Map<string, string>()
  for (const key of keys) {
    const entry = model.entries.get(key)
    if (!entry) continue
    const { label, detail } = entryWords(entry)
    const node = entry.type === 'node' ? entry.node : null
    const outcome = node ? nodeFacts(node).outcome : null
    const parts = [detail ? `${label}: ${detail}` : label]
    if (node?.kind === 'ghost') parts.push('Transcript not on disk')
    if (outcome) parts.push(outcomeWords(outcome))
    base.set(key, parts.join(', '))
  }
  const seen = new Map<string, number>()
  for (const v of base.values()) seen.set(v, (seen.get(v) ?? 0) + 1)
  return new Map([...base].map(([k, v]) => [k, (seen.get(v) ?? 0) > 1 ? `${v} (${k})` : v]))
}

/** Ranks in recorded order: neighbours with one non-null `parallel_group` share a rank (S10). */
export function stepRanks(items: Step[]): Step[][] {
  const ranks: Step[][] = []
  let group: string | null = null
  for (const s of items.slice(0, MAX_STEP_NODES)) {
    if (s.parallel_group !== null && s.parallel_group === group) ranks[ranks.length - 1].push(s)
    else ranks.push([s])
    group = s.parallel_group
  }
  return ranks
}
