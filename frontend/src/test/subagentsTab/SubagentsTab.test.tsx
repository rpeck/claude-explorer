/**
 * Issue #46 P1-18: the Subagents tab on the Activity page, with MSW mocks of
 * the graph and steps routes (P1-13 comes later). AT3, G3 A, the two switches
 * (S15), G6 N, G7 N, focus (S11), the UI-controls rule, G10 A, the keys
 * (R20), IR5 (Enter), FK6 (Enter), and the Codex nodes. Assumed names:
 * harness.tsx.
 *
 * Every `it.fails` fails today because `SubagentsTab` is the P1-14 skeleton:
 * an empty div with no request, no controls, and no Tree (checked one by
 * one); the reason is named above each group.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import {
  AGENT_A,
  AGENT_B,
  CODEX_CHILD,
  CODEX_ROOT,
  COMPACT,
  COWORK,
  DESKTOP,
  FORK,
  GHOST,
  SESSION,
  ccGraph,
  chooseTree,
  codexGraph,
  currentPath,
  emptyGraph,
  findControl,
  findTree,
  focusTree,
  ghostOnlyGraph,
  internalGroup,
  internalOnlyGraph,
  isDisabled,
  isOn,
  localStore,
  moveTo,
  ownText,
  press,
  queryControl,
  renderActivity,
  resetPrefs,
  rowOf,
  rows,
  selectedRow,
  serve,
  setControl,
  settle,
  subagentsUrl,
  tooltipOf,
  wideGraph,
} from './harness'

beforeEach(() => resetPrefs())

const nodeIds = () => rows().map((r) => r.getAttribute('data-node-id')).filter((id): id is string => !!id && id !== SESSION && id !== CODEX_ROOT)

describe('AT3: which centers have Activity (46 P1-18)', () => {
  // Fails today: the skeleton renders no text.
  it.fails('a Desktop center says "Activity is not available for this source" and requests no graph or steps', async () => {
    const served = serve()
    renderActivity(subagentsUrl(DESKTOP))
    expect(await screen.findByText('Activity is not available for this source', {}, { timeout: 2000 })).toBeInTheDocument()
    await settle(200)
    expect(served.graph).toHaveLength(0)
    expect(served.steps).toHaveLength(0)
  })

  it('no center gives the list scope and requests no graph', async () => {
    const served = serve()
    renderActivity(subagentsUrl(null))
    expect(screen.getByTestId('subagents-tab')).toHaveAttribute('data-scope', 'list')
    await settle(200)
    expect(served.graph).toHaveLength(0)
    expect(screen.queryByText('Activity is not available for this source')).toBeNull()
  })

  // Fails today: the skeleton sends no graph request.
  it.fails('a Claude Code and a Cowork center request their graph (control)', async () => {
    const served = serve({ [SESSION]: ccGraph(), [COWORK]: { ...emptyGraph(), session_uuid: COWORK, source: 'CLAUDE_COWORK' } })
    const first = renderActivity(subagentsUrl(SESSION))
    await waitFor(() => expect(served.graph.map((u) => u.pathname)).toContain(`/api/conversations/${SESSION}/subagents`), { timeout: 2000 })
    first.unmount()
    renderActivity(subagentsUrl(COWORK))
    await waitFor(() => expect(served.graph.map((u) => u.pathname)).toContain(`/api/conversations/${COWORK}/subagents`), { timeout: 2000 })
    expect(screen.queryByText('Activity is not available for this source')).toBeNull()
  })
})

// Fails today: the skeleton renders no controls.
describe('G3 A: when the Subagents switch is disabled (46 P1-18)', () => {
  it.fails('disabled, with "This session has no subagents", only when the graph has no nodes; Tool calls still toggles', async () => {
    const served = serve({ [SESSION]: emptyGraph() })
    renderActivity(subagentsUrl(SESSION))
    await waitFor(() => expect(served.graph.length).toBeGreaterThan(0))
    await waitFor(() => expect(isDisabled(queryControl('Subagents')!)).toBe(true), { timeout: 2000 })
    expect(tooltipOf(queryControl('Subagents')!)).toContain('This session has no subagents')
    const calls = await findControl('Tool calls')
    expect(isDisabled(calls)).toBe(false)
    const was = isOn(calls)
    fireEvent.click(calls)
    await waitFor(() => expect(isOn(queryControl('Tool calls')!)).toBe(!was))
  })

  it.fails.each([
    ['only internal runs', internalOnlyGraph],
    ['only ghost agents', ghostOnlyGraph],
  ])('enabled for a session with %s', async (_label, graph) => {
    serve({ [SESSION]: graph() })
    renderActivity(subagentsUrl(SESSION))
    const sw = await findControl('Subagents')
    await settle(100)
    expect(isDisabled(sw)).toBe(false)
  })
})

// Fails today: the skeleton renders no controls and no Tree.
describe('S15: the two switches (46 P1-18)', () => {
  it.fails('Subagents on, Tool calls off (the default): the hierarchy, and no steps request', async () => {
    const served = serve()
    renderActivity(subagentsUrl(SESSION))
    expect(isOn(await findControl('Subagents'))).toBe(true)
    expect(isOn(await findControl('Tool calls'))).toBe(false)
    await chooseTree()
    await waitFor(() => expect(rowOf(AGENT_A)).toBeDefined())
    expect(rowOf(AGENT_B)).toBeDefined()
    await settle(100)
    expect(served.steps).toHaveLength(0)
  })

  it.fails('both on: the same hierarchy, and at most one scope loads its calls', async () => {
    const served = serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await waitFor(() => expect(rowOf(AGENT_B)).toBeDefined())
    const before = nodeIds().sort()
    await setControl('Tool calls', true)
    await settle(150)
    expect(nodeIds().filter((id) => before.includes(id)).sort()).toEqual(before)
    expect(new Set(served.steps.map((u) => u.searchParams.get('agent_id'))).size).toBeLessThanOrEqual(1)
  })

  it.fails("Subagents off, Tool calls on: only the session's own calls, in order; an Agent call is a plain step", async () => {
    const served = serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await setControl('Subagents', false)
    await setControl('Tool calls', true)
    await waitFor(() => expect(served.steps.some((u) => u.searchParams.get('agent_id') === null)).toBe(true))
    const text = await waitFor(() => {
      const t = screen.getByRole('tree').textContent ?? ''
      expect(t).toContain('ls src')
      return t
    })
    expect(text.indexOf('ls src')).toBeLessThan(text.indexOf('List the files'))
    expect(nodeIds()).toEqual([])
    expect(served.steps.every((u) => u.searchParams.get('agent_id') === null)).toBe(true)
  })

  it.fails('both off: "Both layers are hidden", and no node', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await setControl('Subagents', false)
    await setControl('Tool calls', false)
    expect(await screen.findByText('Both layers are hidden')).toBeInTheDocument()
    expect(nodeIds()).toEqual([])
  })
})

// Fails today: the skeleton sends no steps request and shows no chips.
describe('G6 N: chips use only data that exists (46 P1-18)', () => {
  it.fails('a node whose calls are not loaded shows "—", and no request fills it', async () => {
    const served = serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await setControl('Tool calls', true)
    await waitFor(() => expect(rowOf(AGENT_A)).toBeDefined())
    await settle(150)
    expect(served.steps.filter((u) => u.searchParams.get('agent_id') !== null)).toEqual([])
    expect(ownText(rowOf(GHOST)!)).toContain('—')
    expect(ownText(rowOf(GHOST)!)).not.toMatch(/\b0\b/)
  })

  it.fails('the focused agent shows its top 3 own-call chips and "more"; no cost, no subtree sum', async () => {
    const served = serve()
    renderActivity(subagentsUrl(SESSION, `&focus=${AGENT_A}`))
    await chooseTree()
    await setControl('Tool calls', true)
    await waitFor(() => expect(served.steps.some((u) => u.searchParams.get('agent_id') === AGENT_A)).toBe(true))
    const tab = screen.getByTestId('subagents-tab')
    await waitFor(() => expect(tab.textContent).toContain('Read (5)'))
    const text = tab.textContent ?? ''
    expect(text).toContain('Bash (3)')
    expect(text).toContain('Grep (2)')
    expect(text).toContain('more')
    expect(text).toContain('own calls')
    expect(text).not.toContain('Edit (1)')
    expect(text).not.toMatch(/\$\s?\d/)
    expect(text).not.toContain('Write') // B's calls never add to A's chips
    expect(served.steps.every((u) => u.searchParams.get('agent_id') === AGENT_A)).toBe(true)
  })
})

// Fails today: the skeleton loads no steps and shows no notice.
describe('G7 N: exact error words (46 P1-18)', () => {
  it.fails('"No errors in inspected activity"; a null is_error is "no error reported" without a success color', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await setControl('Subagents', false)
    await setControl('Tool calls', true)
    expect(await screen.findByText(/No errors in inspected activity/, {}, { timeout: 2000 })).toBeInTheDocument()
    // B's error is in a transcript the user never opened.
    expect(screen.queryByText(/^No errors\.?$/)).toBeNull()
    const nulls = screen.getAllByText(/no error reported/)
    for (const el of nulls) {
      for (let e: Element | null = el; e && e !== document.body; e = e.parentElement) {
        expect(e.getAttribute('class') ?? '').not.toMatch(/green|emerald|success/)
      }
    }
  })
})

// Fails today: the skeleton ignores `focus` and renders no Tree.
describe('S11: focus in the URL (46 P1-18)', () => {
  let scrolled: Element[] = []
  beforeEach(() => {
    scrolled = []
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      scrolled.push(this)
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it.fails('`focus=` selects the node, opens its ancestors, and scrolls to it', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION, `&focus=${AGENT_B}`))
    await chooseTree()
    await waitFor(() => expect(selectedRow()?.getAttribute('data-node-id')).toBe(AGENT_B))
    const row = rowOf(AGENT_B)!
    expect(scrolled.some((el) => el === row || row.contains(el))).toBe(true)
  })

  it.fails('focused with Tool calls off, the tab offers "Show calls"', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION, `&focus=${AGENT_A}`))
    await chooseTree()
    expect(await screen.findByRole('button', { name: 'Show calls' })).toBeInTheDocument()
  })

  it.fails('a Codex center on a child thread shows the root graph with the child selected', async () => {
    const served = serve({ [CODEX_ROOT]: codexGraph() })
    renderActivity(subagentsUrl(CODEX_CHILD))
    await chooseTree()
    await waitFor(() => expect(selectedRow()?.getAttribute('data-node-id')).toBe(CODEX_CHILD))
    expect(served.graph.length).toBeGreaterThan(0)
  })
})

// Fails today: no controls, no Tree.
describe('UI-controls rule: a switch applies to every node, also the focused or selected one (46 P1-18)', () => {
  it.fails('Subagents off hides the focused node and its child too', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION, `&focus=${AGENT_B}`))
    await chooseTree()
    await waitFor(() => expect(rowOf(AGENT_B)).toBeDefined())
    await setControl('Subagents', false)
    await waitFor(() => expect(rowOf(AGENT_B)).toBeUndefined())
    expect(nodeIds()).toEqual([])
  })

  it.fails('Subagents off hides the keyboard-selected row', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await waitFor(() => expect(rowOf(AGENT_A)).toBeDefined())
    focusTree()
    moveTo((r) => r.getAttribute('data-node-id') === AGENT_A)
    await setControl('Subagents', false)
    await waitFor(() => expect(rowOf(AGENT_A)).toBeUndefined())
    expect(nodeIds()).toEqual([])
  })
})

// Fails today: no controls are rendered or saved.
describe('G10 A: the view and the switches are optional and saved (46 P1-18)', () => {
  it.fails('an old preferences record loads the defaults: Subagents on, Tool calls off, Graph for 50 agents or fewer', async () => {
    resetPrefs({ theme: 'dark', 'activity:lastTab': 'subagents' })
    serve()
    renderActivity(subagentsUrl(SESSION))
    expect(isOn(await findControl('Subagents'))).toBe(true)
    expect(isOn(await findControl('Tool calls'))).toBe(false)
    await waitFor(() => expect(isOn(queryControl('Graph')!)).toBe(true))
    expect(isOn(queryControl('Tree')!)).toBe(false)
  })

  it.fails('the Tree is the default view above 50 agents (R18)', async () => {
    serve({ [SESSION]: wideGraph(60) })
    renderActivity(subagentsUrl(SESSION))
    await findTree()
    expect(isOn(await findControl('Tree'))).toBe(true)
  })

  it.fails('a chosen view and switch state come back after a remount with a new query client', async () => {
    serve()
    const first = renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await setControl('Tool calls', true)
    await setControl('Subagents', false)
    await settle(200)
    first.unmount()
    // Only the preferences API keeps them now.
    localStore.clear()
    serve()
    renderActivity(subagentsUrl(SESSION))
    await waitFor(() => expect(isOn(queryControl('Tree')!)).toBe(true), { timeout: 2000 })
    expect(isOn(queryControl('Tool calls')!)).toBe(true)
    expect(isOn(queryControl('Subagents')!)).toBe(false)
  })
})

// Fails today: no Tree.
describe('R20: Tree keys (46 P1-18)', () => {
  async function openTree(prefs: Record<string, unknown> = {}) {
    resetPrefs(prefs)
    serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await waitFor(() => expect(rowOf(AGENT_A)).toBeDefined())
    focusTree()
  }
  const indexOfSelected = () => rows().indexOf(selectedRow()!)

  it.fails('Arrow Down and Up move the selection', async () => {
    await openTree()
    press('ArrowDown')
    const i = indexOfSelected()
    expect(i).toBeGreaterThanOrEqual(0)
    press('ArrowDown')
    expect(indexOfSelected()).toBe(i + 1)
    press('ArrowUp')
    expect(indexOfSelected()).toBe(i)
  })

  it.fails('Vim mode: j, k, g, G', async () => {
    await openTree({ keyboardMode: 'vim' })
    press('j')
    const i = indexOfSelected()
    expect(i).toBeGreaterThanOrEqual(0)
    press('j')
    expect(indexOfSelected()).toBe(i + 1)
    press('k')
    expect(indexOfSelected()).toBe(i)
    press('G')
    expect(indexOfSelected()).toBe(rows().length - 1)
    press('g')
    expect(indexOfSelected()).toBe(0)
  })

  it.fails('Emacs mode: Ctrl+n and Ctrl+p', async () => {
    await openTree({ keyboardMode: 'emacs' })
    press('n', { ctrlKey: true })
    const i = indexOfSelected()
    expect(i).toBeGreaterThanOrEqual(0)
    press('n', { ctrlKey: true })
    expect(indexOfSelected()).toBe(i + 1)
    press('p', { ctrlKey: true })
    expect(indexOfSelected()).toBe(i)
  })

  it.fails('Right opens a group and Left folds it', async () => {
    await openTree()
    moveTo((r) => r === internalGroup())
    expect(internalGroup()!.getAttribute('aria-expanded')).toBe('false')
    press('ArrowRight')
    await waitFor(() => expect(internalGroup()!.getAttribute('aria-expanded')).toBe('true'))
    expect(rowOf(COMPACT)).toBeDefined()
    press('ArrowLeft')
    await waitFor(() => expect(internalGroup()!.getAttribute('aria-expanded')).toBe('false'))
    expect(rowOf(COMPACT)).toBeUndefined()
  })

  it.fails('Enter on an agent opens its route', async () => {
    await openTree()
    moveTo((r) => r.getAttribute('data-node-id') === AGENT_A)
    press('Enter')
    await waitFor(() => expect(currentPath()).toBe(`/conversations/${SESSION}/agents/${AGENT_A}`))
  })
})

// Fails today: no Tree.
describe('Enter opens each node kind (IR5, FK6, Codex) (46 P1-18)', () => {
  it.fails('IR5: Enter on an internal run opens its agent route', async () => {
    serve({ [SESSION]: internalOnlyGraph() })
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await waitFor(() => expect(rowOf(COMPACT)).toBeDefined())
    focusTree()
    moveTo((r) => r.getAttribute('data-node-id') === COMPACT)
    press('Enter')
    await waitFor(() => expect(currentPath()).toBe(`/conversations/${SESSION}/agents/${COMPACT}`))
  })

  it.fails('FK6: Enter on a fork opens the fork conversation', async () => {
    serve()
    renderActivity(subagentsUrl(SESSION))
    await chooseTree()
    await waitFor(() => expect(rowOf(FORK)).toBeDefined())
    focusTree()
    moveTo((r) => r.getAttribute('data-node-id') === FORK)
    press('Enter')
    await waitFor(() => expect(currentPath()).toBe(`/conversations/${FORK}`))
  })

  it.fails('a Codex subagent opens its own conversation', async () => {
    serve({ [CODEX_ROOT]: codexGraph() })
    renderActivity(subagentsUrl(CODEX_ROOT))
    await chooseTree()
    await waitFor(() => expect(rowOf(CODEX_CHILD)).toBeDefined())
    focusTree()
    moveTo((r) => r.getAttribute('data-node-id') === CODEX_CHILD)
    press('Enter')
    await waitFor(() => expect(currentPath()).toBe(`/conversations/${CODEX_CHILD}`))
  })
})
