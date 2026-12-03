/**
 * Issue #46 P1-18: the Tree of a subagent graph (`AgentTree`), on its own.
 * G1 N (one row per node, nesting by edges, ui-words labels and outcomes),
 * the groups ("Unlinked", "Internal runs (N)", Codex nodes, fork nodes),
 * IR5 (the fold), FK6 Tree part (the fork icon), G9 N Tree part (rows do not
 * follow the churning contexts). Assumed names: harness.tsx.
 *
 * Every `it.fails` fails today because `AgentTree` is the P1-14 skeleton,
 * which renders nothing: no `role="tree"`, no rows (checked one by one).
 */
import { Profiler, useEffect, type ProfilerOnRenderCallback, type ReactElement } from 'react'
import { beforeEach, describe, expect, it } from 'vitest'
import { act, waitFor } from '@testing-library/react'
import { useSettings } from '@/contexts/SettingsContext'
import { useSearchPanel } from '@/contexts/SearchPanelContext'
import { useBookmarks } from '@/contexts/BookmarkContext'
import {
  AGENT_A,
  AGENT_B,
  ASIDE,
  CODEX_CHILD,
  CODEX_COMPACT,
  CODEX_GRANDCHILD,
  CODEX_REVIEW,
  COMPACT,
  CONTINUED,
  FORK,
  GHOST,
  UNLINKED,
  WF_AGENT,
  ancestors,
  ccGraph,
  codexGraph,
  findTree,
  internalGroup,
  internalOnlyGraph,
  ownText,
  parentRow,
  resetPrefs,
  rowByText,
  rowOf,
  rows,
  rowsOf,
  renderTree,
  serve,
  settle,
  svgClasses,
  tree,
  unlinkedGroup,
  wideGraph,
} from './harness'

beforeEach(() => {
  resetPrefs()
  serve()
})

describe('G1: the Tree renders the graph (46 P1-18)', () => {
  it('one row per node, except the folded internal runs', async () => {
    const graph = ccGraph()
    renderTree({ graph })
    await findTree()
    for (const n of graph.agents.filter((a) => a.kind !== 'internal')) {
      expect(rowsOf(n.id), n.id).toHaveLength(1)
    }
  })

  it('nests rows by the topology edges', async () => {
    renderTree({ graph: ccGraph() })
    await findTree()
    // spawned: A -> B
    expect(parentRow(rowOf(AGENT_B)!)).toBe(rowOf(AGENT_A))
    // member: the workflow run's row holds its agent
    const wfRow = rowByText(/^Workflow: review-and-fix/)
    expect(wfRow).toBeDefined()
    expect(parentRow(rowOf(WF_AGENT)!)).toBe(wfRow)
    // an agent with no call link sits in "Unlinked"
    expect(parentRow(rowOf(UNLINKED)!)).toBe(unlinkedGroup())
    // B comes after A in reading order
    const all = rows()
    expect(all.indexOf(rowOf(AGENT_B)!)).toBeGreaterThan(all.indexOf(rowOf(AGENT_A)!))
  })

  it('labels each node kind with the ui-words (§2)', async () => {
    renderTree({ graph: ccGraph() })
    await findTree()
    const a = ownText(rowOf(AGENT_A)!)
    expect(a).toContain('Agent')
    expect(a).toContain('general-purpose')
    expect(a).toContain('List the files')
    const ghost = ownText(rowOf(GHOST)!)
    expect(ghost).toContain('Agent')
    expect(ghost).toContain('Transcript not on disk')
    expect(ownText(rowOf(WF_AGENT)!)).toContain('Workflow agent')
    const fork = ownText(rowOf(FORK)!)
    expect(fork).toContain('Fork')
    expect(fork).toContain('Try the other parser')
    expect(fork).not.toMatch(/subagent/i)
    const cont = ownText(rowOf(CONTINUED)!)
    expect(cont).toContain('Continued')
    expect(cont).toContain('Refactor the parser, part 2')
    expect(cont).not.toMatch(/fork/i)
  })

  it('a workflow run without a name is "Workflow"', async () => {
    const graph = ccGraph()
    graph.workflows[0].name = null
    renderTree({ graph })
    await findTree()
    expect(parentRow(rowOf(WF_AGENT)!)).toBe(rowByText(/^Workflow\b(?!:)/))
  })

  it('shows outcomes with the ui-words (§3): never "running"', async () => {
    renderTree({ graph: ccGraph() })
    await findTree()
    expect(ownText(rowOf(AGENT_A)!)).toContain('completed')
    expect(ownText(rowOf(AGENT_B)!)).toContain('launched; completion not observed')
    expect(ownText(rowOf(WF_AGENT)!)).toContain('future_state_x')
    expect(tree().textContent ?? '').not.toMatch(/\brunning\b/i)
  })
})

describe('Groups (46 P1-18)', () => {
  it('"Unlinked" holds only agents with no call link', async () => {
    renderTree({ graph: ccGraph() })
    await findTree()
    const group = unlinkedGroup()
    expect(group).toBeDefined()
    for (const id of [AGENT_A, AGENT_B, GHOST, WF_AGENT, FORK, CONTINUED]) {
      expect(ancestors(rowOf(id)!), id).not.toContain(group)
    }
  })

  it('no "Unlinked" group when every agent is linked', async () => {
    const graph = ccGraph()
    graph.agents = graph.agents.filter((a) => a.id !== UNLINKED)
    renderTree({ graph })
    await findTree()
    expect(rowOf(AGENT_A)).toBeDefined()
    expect(unlinkedGroup()).toBeUndefined()
  })

  it('Codex nodes nest by their spawn edges; a review thread shows under its parent, not in "Unlinked"', async () => {
    renderTree({ graph: codexGraph() })
    await findTree()
    expect(ownText(rowOf(CODEX_CHILD)!)).toContain('Count the tests')
    expect(parentRow(rowOf(CODEX_GRANDCHILD)!)).toBe(rowOf(CODEX_CHILD))
    const review = rowOf(CODEX_REVIEW)
    expect(review).toBeDefined()
    expect(ownText(review!)).toContain('Review the diff')
    expect(ancestors(review!)).not.toContain(unlinkedGroup())
    expect(rowOf(CODEX_COMPACT)).toBeUndefined() // folded
    expect(ownText(internalGroup()!)).toContain('Internal runs (1)')
  })

  it('FK6 (Tree): a fork node has its own icon, unlike an agent', async () => {
    renderTree({ graph: ccGraph() })
    await findTree()
    const fork = svgClasses(rowOf(FORK)!)
    const agent = svgClasses(rowOf(GHOST)!)
    expect(fork.size).toBeGreaterThan(0)
    expect([...fork].some((c) => !agent.has(c))).toBe(true)
  })
})

describe('IR5: "Internal runs (N)" (46 P1-18)', () => {
  it('starts folded, with its count, and never in "Unlinked"', async () => {
    renderTree({ graph: ccGraph() })
    await findTree()
    const group = internalGroup()
    expect(group).toBeDefined()
    expect(ownText(group!)).toContain('Internal runs (2)')
    expect(group!.getAttribute('aria-expanded')).toBe('false')
    expect(rowOf(COMPACT)).toBeUndefined()
    expect(rowOf(ASIDE)).toBeUndefined()
  })

  it('opens for a session with only internal runs, with their kind labels', async () => {
    renderTree({ graph: internalOnlyGraph() })
    await findTree()
    const group = internalGroup()
    expect(group!.getAttribute('aria-expanded')).toBe('true')
    expect(ownText(rowOf(COMPACT)!)).toContain('Compaction')
    expect(ownText(rowOf(ASIDE)!)).toContain('Side question')
    expect(parentRow(rowOf(COMPACT)!)).toBe(group)
    expect(unlinkedGroup()).toBeUndefined()
  })

  it('a Codex compact thread follows the same rule (one rule for both sources)', async () => {
    const graph = codexGraph()
    graph.agents = graph.agents.filter((a) => a.id === CODEX_COMPACT)
    graph.edges = []
    renderTree({ graph })
    await findTree()
    expect(internalGroup()!.getAttribute('aria-expanded')).toBe('true')
    expect(ownText(rowOf(CODEX_COMPACT)!)).toContain('Compaction')
  })
})

// ---------------------------------------------------------------- G9 (Tree)

const N = 120
let commits = 0
const onRender: ProfilerOnRenderCallback = (_id, phase) => {
  if (phase !== 'mount') commits += 1
}

type Controls = {
  settings: ReturnType<typeof useSettings>
  search: ReturnType<typeof useSearchPanel>
  bookmarks: ReturnType<typeof useBookmarks>
}
const canary = { renders: 0, controls: null as Controls | null }

/** Subscribes to all three contexts: proves that each flip happened. */
function Canary() {
  const controls = { settings: useSettings(), search: useSearchPanel(), bookmarks: useBookmarks() }
  useEffect(() => {
    canary.renders += 1
    canary.controls = controls
  })
  return null
}

/** Breaks invariant 1 on purpose: proves the counter sees a subscriber. */
function SettingsReader() {
  const { showCodeMode } = useSettings()
  return <span hidden>{String(showCodeMode)}</span>
}

describe('G9 (Tree): the Tree does not follow the churning contexts (46 P1-18)', () => {
  it('the counter sees a subtree that reads a churning context (control)', async () => {
    commits = 0
    canary.renders = 0
    renderTree({ graph: wideGraph(N) }, (ui) => (
      <>
        <Canary />
        <Profiler id="tree" onRender={onRender}>
          {ui}
          <SettingsReader />
        </Profiler>
      </>
    ))
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    await settle()
    const before = commits
    await act(async () => canary.controls!.settings.setShowCodeMode(!canary.controls!.settings.showCodeMode))
    await settle()
    expect(commits - before).toBeGreaterThan(0)
  })

  it('flips of SettingsContext, SearchPanelContext, and BookmarksContext commit no Tree render; a prop change does', async () => {
    commits = 0
    canary.renders = 0
    const graph = wideGraph(N)
    const wrap = (ui: ReactElement) => (
      <>
        <Canary />
        <Profiler id="tree" onRender={onRender}>
          {ui}
        </Profiler>
      </>
    )
    const { rerenderTree } = renderTree({ graph }, wrap)
    await waitFor(() => expect(canary.controls?.bookmarks.isLoaded).toBe(true))
    await findTree()
    await settle()
    // The rows show their content: the test is not about an empty tree.
    expect(rows().filter((r) => r.getAttribute('data-node-id')).length).toBeGreaterThanOrEqual(N)

    const before = { commits }
    const c = () => canary.controls!
    const flips: [string, () => unknown][] = [
      ['showCodeMode', () => c().settings.setShowCodeMode(!c().settings.showCodeMode)],
      ['expandAllTools', () => c().settings.setExpandAllTools(!c().settings.expandAllTools)],
      ['search panel', () => c().search.toggle()],
      ['context size', () => c().search.setContextSize(c().search.contextSize === 'full' ? 'snippet' : 'full')],
      ['bookmarks', () => c().bookmarks.reload()],
    ]
    // Each flip must reach the context subscribers (the canary) before the next one.
    for (const [name, flip] of flips) {
      const seen = canary.renders
      await act(async () => {
        await flip()
      })
      await waitFor(() => expect(canary.renders, name).toBeGreaterThan(seen))
    }
    await settle()
    expect(commits - before.commits).toBe(0)

    // A prop change that changes the shown content re-renders.
    const changed = { ...graph, agents: graph.agents.map((a, i) => (i === 7 ? { ...a, description: 'Agent task seven, renamed' } : a)) }
    rerenderTree({ graph: changed })
    await settle()
    expect(commits - before.commits).toBeGreaterThan(0)
    expect(ownText(rowOf(changed.agents[7].id)!)).toContain('Agent task seven, renamed')
  })
})
