/**
 * Issue #46 P1-17, H3 unit parts: the agent route's breadcrumb (plan §3
 * P1-17; old test cases H3, "Session › Agent A › Agent B").
 *
 * - One link per level, from the `?resolve=<agent>` graph (models.md §5),
 *   and the current level as text.
 * - Each link opens its level at the call to the next level
 *   (`#tool-<tool_use_id>`, plan §10).
 * - A Codex subagent thread links to its parent through the breadcrumb
 *   (ui-words §4: not through the old "Parent:" row).
 *
 * Every `it.fails` waits for P1-17 (reason "46 P1-17"). Names: harness.tsx.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import {
  AGENT_A,
  AGENT_B,
  BREADCRUMB_NAME,
  CODEX_CALL,
  CODEX_CHILD,
  CODEX_ROOT,
  SESSION,
  TOOL_A,
  TOOL_B,
  agentDetail,
  codexGraph,
  currentLocation,
  detail,
  nestedGraph,
  pageTitle,
  renderPage,
  serve,
  sessionMessages,
  splitHref,
  toolHash,
} from './harness'

afterEach(() => vi.restoreAllMocks())

function serveNested() {
  return serve({
    conversations: [detail({ messages: sessionMessages() })],
    agents: [
      agentDetail(AGENT_A, { name: 'Plan the parser work', agent_description: 'Plan the parser work' }),
      agentDetail(AGENT_B, { name: 'Count the tests', agent_description: 'Count the tests' }),
    ],
    graph: nestedGraph(),
  })
}

async function breadcrumb(): Promise<HTMLElement> {
  await pageTitle()
  return screen.findByRole('navigation', { name: BREADCRUMB_NAME })
}

/** Wait until the breadcrumb holds `n` links (it fills after the graph call). */
async function breadcrumbLinks(n: number): Promise<HTMLAnchorElement[]> {
  const nav = await breadcrumb()
  let links: HTMLAnchorElement[] = []
  await waitFor(() => {
    links = within(nav).queryAllByRole('link') as HTMLAnchorElement[]
    expect(links, 'breadcrumb links').toHaveLength(n)
  })
  return links
}

describe('P1-17 breadcrumb: one link per level from the ?resolve= ancestry', () => {
  // 46 P1-17
  it.fails('asks the graph route with resolve=<agent> on an agent route', async () => {
    const served = serveNested()
    renderPage(`/conversations/${SESSION}/agents/${AGENT_B}`)
    await pageTitle()
    await waitFor(() => expect(served.resolves).toContainEqual({ uuid: SESSION, resolve: AGENT_B }))
  })

  // 46 P1-17
  it.fails('shows "Session › Agent A › Agent B": a link per ancestor, the current level as text', async () => {
    serveNested()
    renderPage(`/conversations/${SESSION}/agents/${AGENT_B}`)
    const links = await breadcrumbLinks(2)
    const nav = await breadcrumb()
    expect(links[1].textContent).toContain('Plan the parser work')
    // The current level: text, marked as the current page, not a link.
    const current = nav.querySelector('[aria-current="page"]')
    expect(current?.textContent).toContain('Count the tests')
    expect(current?.closest('a')).toBeNull()
  })

  // 46 P1-17
  it.fails('each link opens its level at the call to the next level (#tool-<id>)', async () => {
    serveNested()
    renderPage(`/conversations/${SESSION}/agents/${AGENT_B}`)
    const [sessionLink, agentLink] = await breadcrumbLinks(2)
    expect(splitHref(sessionLink).path).toBe(`/conversations/${SESSION}`)
    expect(splitHref(sessionLink).hash).toBe(toolHash(TOOL_A))
    expect(splitHref(agentLink).path).toBe(`/conversations/${SESSION}/agents/${AGENT_A}`)
    expect(splitHref(agentLink).hash).toBe(toolHash(TOOL_B))
  })

  // 46 P1-17
  it.fails('a click on the middle link opens agent A', async () => {
    serveNested()
    renderPage(`/conversations/${SESSION}/agents/${AGENT_B}`)
    const [, agentLink] = await breadcrumbLinks(2)
    fireEvent.click(agentLink)
    await waitFor(() => expect(currentLocation().path).toBe(`/conversations/${SESSION}/agents/${AGENT_A}`))
    expect(currentLocation().hash).toBe(toolHash(TOOL_B))
    await waitFor(() => expect(document.querySelector('h1')?.textContent).toContain('Plan the parser work'))
  })

  it('a click on the first link opens the session', async () => {
    serveNested()
    renderPage(`/conversations/${SESSION}/agents/${AGENT_A}`)
    const nav = await breadcrumb()
    const first = within(nav).getAllByRole('link')[0]
    fireEvent.click(first)
    await waitFor(() => expect(currentLocation().path).toBe(`/conversations/${SESSION}`))
    await waitFor(() => expect(document.querySelector('h1')?.textContent).toContain('Refactor the parser'))
  })
})

describe('P1-17 breadcrumb: a Codex subagent thread', () => {
  // 46 P1-17
  it.fails('links to its parent thread at the spawn call', async () => {
    serve({
      conversations: [
        detail({ uuid: CODEX_ROOT, name: 'Fix the parser', source: 'CODEX', child_uuids: [CODEX_CHILD] }),
        detail({ uuid: CODEX_CHILD, name: 'Scout: callers of parse', source: 'CODEX', parent_uuid: CODEX_ROOT }),
      ],
      graph: codexGraph(),
    })
    renderPage(`/conversations/${CODEX_CHILD}`)
    const links = await breadcrumbLinks(1)
    expect(splitHref(links[0]).path).toBe(`/conversations/${CODEX_ROOT}`)
    expect(splitHref(links[0]).hash).toBe(toolHash(CODEX_CALL))
  })
})
