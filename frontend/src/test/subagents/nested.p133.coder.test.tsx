/** Issue #46 P1-33, the coder's own checks: the graph's answers add up, and the tab asks for its focus. */
import { beforeEach, describe, expect, it } from 'vitest'
import { screen, waitFor } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { addKnown, buildTreeModel } from '@/components/subagents/agentTreeModel'
import type { SubagentEdge, SubagentGraph } from '@/lib/types'
import {
  AGENT_A,
  AGENT_B,
  GHOST,
  SESSION,
  UNLINKED,
  edge,
  graphOf,
  inv,
  node,
  renderActivity,
  resetPrefs,
  serve,
  subagentsUrl,
} from '../subagentsTab/harness'

const call = (source: string, target: string): SubagentEdge => ({ ...edge('spawned', source, target), tool_use_id: 't1' })
const agents = () => [node(AGENT_A), node(AGENT_B, { evidence: 'partial' }), node(UNLINKED)]
const plain = () => graphOf(agents(), [edge('spawned', AGENT_A, AGENT_B), edge('spawned', SESSION, AGENT_A)])
const parents = (g: SubagentGraph) => Object.fromEntries(buildTreeModel(g).parent)

describe('addKnown (46 P1-33)', () => {
  it('a later answer keeps the links, the facts, and the ghosts of an earlier one', () => {
    const found = graphOf(
      [node(AGENT_A), node(AGENT_B, { invocations: [inv('completed')] }), node(UNLINKED), node(GHOST, { kind: 'ghost' })],
      [call(AGENT_A, AGENT_B), edge('spawned', SESSION, AGENT_A), call(AGENT_B, UNLINKED), call(AGENT_A, GHOST), edge('messaged', AGENT_B, AGENT_A)],
    )
    for (const resolved of [true, false]) {
      const g = addKnown(plain(), found, resolved)
      expect(parents(g)).toEqual(parents(found))
      expect(g.agents.find((n) => n.id === AGENT_B)?.invocations).toHaveLength(1)
      expect(g.edges.find((e) => e.target === AGENT_B)?.tool_use_id).toBe('t1')
      expect(g.edges.filter((e) => e.kind === 'messaged')).toHaveLength(1)
    }
  })

  it('a ?resolve= answer moves no node; a plain answer places it', () => {
    const other = graphOf(agents(), [call(UNLINKED, AGENT_B)])
    expect(parents(addKnown(other, plain(), true))[AGENT_B]).toBe(AGENT_A)
    expect(parents(addKnown(other, plain(), false))[AGENT_B]).toBe(UNLINKED)
  })

  it('the rows do not depend on the order of the answers', () => {
    const base = graphOf(agents(), [edge('spawned', SESSION, AGENT_A), edge('spawned', AGENT_A, AGENT_B)])
    const one = graphOf(agents(), [...base.edges, call(SESSION, UNLINKED)])
    const two = graphOf(agents(), [edge('spawned', SESSION, AGENT_A), call(AGENT_A, AGENT_B)])
    const a = addKnown(two, addKnown(one, base, true), true)
    const b = addKnown(one, addKnown(two, base, true), true)
    expect(a.edges).toEqual(b.edges)
    expect(a.edges).toHaveLength(3)
  })
})

describe('the Subagents tab with a focus (46 P1-33)', () => {
  beforeEach(() => resetPrefs())

  it.each(['tree', 'graph'])('asks ?resolve=<focus> and shows the caller that the answer finds (%s)', async (view) => {
    resetPrefs({ 'activity:subagentsView': view })
    serve({ [SESSION]: plain() })
    const asked: (string | null)[] = []
    server.use(
      http.get('/api/conversations/:uuid/subagents', ({ request }) => {
        const resolve = new URL(request.url).searchParams.get('resolve')
        asked.push(resolve)
        const g = plain()
        return HttpResponse.json(resolve ? { ...g, edges: [...g.edges, call(AGENT_B, UNLINKED)] } : g)
      }),
    )
    renderActivity(subagentsUrl(SESSION, `&focus=${UNLINKED}`))
    await waitFor(() => expect(asked).toEqual([null, UNLINKED]))
    await waitFor(() => {
      const path = screen.getByTestId(`agent-${view}-breadcrumb`)
      expect(path).toHaveTextContent('Session')
      expect(path).not.toHaveTextContent('Unlinked')
    })
  })

  it('an unknown focus sends no ?resolve=', async () => {
    const served = serve({ [SESSION]: plain() })
    renderActivity(subagentsUrl(SESSION, '&focus=nobody'))
    expect(await screen.findByText('No subagent nobody in this session')).toBeInTheDocument()
    expect(served.graph.map((u) => u.search)).toEqual([''])
  })
})
