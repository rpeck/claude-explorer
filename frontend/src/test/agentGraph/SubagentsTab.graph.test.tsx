/**
 * Issue #46 P1-19: the Graph on the Activity page's Subagents tab, with MSW
 * mocks of the graph and steps routes. G2 (the default view, R18: Graph for
 * 50 agents or fewer, Tree above; a saved choice wins; the user can switch
 * both) and FK6 Graph part (Enter on a fork node opens the conversation).
 * Assumed names: harness.tsx.
 *
 * Each `it.fails` fails today for the reason named above it: `SubagentsTab`
 * defaults to the Tree, and `AgentGraph` is the P1-14 skeleton, which renders
 * nothing (checked one by one).
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { act, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import {
  AGENT_A,
  FORK,
  SESSION,
  currentPath,
  findControl,
  findGraph,
  findGraphNode,
  findTree,
  graphNodes,
  graphRoot,
  isOn,
  queryControl,
  renderActivity,
  resetPrefs,
  serve,
  setControl,
  settle,
  subagentsUrl,
  wideGraph,
} from './harness'

beforeEach(() => {
  resetPrefs()
})

describe('G2: the default view by agent count (R18) (46 P1-19)', () => {
  // Fails today: the default is the Tree for every count.
  it.fails('50 agents open in the Graph', async () => {
    serve({ [SESSION]: wideGraph(50) })
    renderActivity(subagentsUrl(SESSION))
    await waitFor(() => expect(isOn(queryControl('Graph')!)).toBe(true), { timeout: 2000 })
    expect(isOn(queryControl('Tree')!)).toBe(false)
    await findGraph()
    await waitFor(() => expect(graphNodes().length).toBeGreaterThanOrEqual(50))
  })

  it('51 agents open in the Tree', async () => {
    serve({ [SESSION]: wideGraph(51) })
    renderActivity(subagentsUrl(SESSION))
    await findTree()
    expect(isOn(await findControl('Tree'))).toBe(true)
    expect(isOn(queryControl('Graph')!)).toBe(false)
    expect(graphRoot()).toBe(null)
  })

  // Fails today: the Graph button shows the skeleton, which renders no graph.
  it.fails('the user can switch both: 50 agents to the Tree, 51 agents to the Graph', async () => {
    serve({ [SESSION]: wideGraph(50) })
    const first = renderActivity(subagentsUrl(SESSION))
    await findGraph()
    await setControl('Tree', true)
    await findTree()
    expect(graphRoot()).toBe(null)
    first.unmount()

    resetPrefs()
    serve({ [SESSION]: wideGraph(51) })
    renderActivity(subagentsUrl(SESSION))
    await findTree()
    await setControl('Graph', true)
    await findGraph()
    await waitFor(() => expect(graphNodes().length).toBeGreaterThanOrEqual(51))
  })

  it('a saved Tree wins for 3 agents', async () => {
    serve({ [SESSION]: wideGraph(3) })
    const first = renderActivity(subagentsUrl(SESSION))
    await setControl('Tree', true)
    await settle(200)
    first.unmount()
    serve({ [SESSION]: wideGraph(3) })
    renderActivity(subagentsUrl(SESSION))
    await findTree()
    expect(isOn(await findControl('Tree'))).toBe(true)
    expect(graphRoot()).toBe(null)
  })

  // Fails today: the saved Graph shows the skeleton, which renders no graph.
  it.fails('a saved Graph wins for 60 agents', async () => {
    serve({ [SESSION]: wideGraph(60) })
    const first = renderActivity(subagentsUrl(SESSION))
    await setControl('Graph', true)
    await settle(200)
    first.unmount()
    serve({ [SESSION]: wideGraph(60) })
    renderActivity(subagentsUrl(SESSION))
    await waitFor(() => expect(isOn(queryControl('Graph')!)).toBe(true), { timeout: 2000 })
    await findGraph()
    await waitFor(() => expect(graphNodes().length).toBeGreaterThanOrEqual(60))
  })
})

describe('FK6 (Graph): Enter on a node opens it (46 P1-19)', () => {
  // Fails today: the Graph renders no node.
  it.fails('Enter on a fork node opens the fork conversation', async () => {
    const user = userEvent.setup()
    serve()
    renderActivity(subagentsUrl(SESSION))
    await setControl('Graph', true)
    const fork = await findGraphNode(FORK)
    act(() => fork.focus())
    await user.keyboard('{Enter}')
    await waitFor(() => expect(currentPath()).toBe(`/conversations/${FORK}`))
  })

  it.fails('Enter on an agent node opens its agent route', async () => {
    const user = userEvent.setup()
    serve()
    renderActivity(subagentsUrl(SESSION))
    await setControl('Graph', true)
    const a = await findGraphNode(AGENT_A)
    act(() => a.focus())
    await user.keyboard('{Enter}')
    await waitFor(() => expect(currentPath()).toBe(`/conversations/${SESSION}/agents/${AGENT_A}`))
  })
})
