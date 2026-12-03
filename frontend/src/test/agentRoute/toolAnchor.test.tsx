/**
 * Issue #46 P1-17, H3 unit parts: the call anchor (plan §10: P1-17 builds the
 * `#tool-<id>` anchor and a reveal that works with Show Tools off).
 *
 * - `/conversations/<session>#tool-<id>` shows that call, also with Show
 *   Tools off, scrolls to it, and highlights it. Show Tools stays off: no
 *   other tool call shows (no exception in UI controls, except the one call
 *   that the link names).
 * - With Show Tools on, every tool call carries its anchor.
 * - The way back from an agent: its breadcrumb's caller link opens the
 *   session at the call (old H3).
 *
 * A scroll is seen as a `scrollIntoView` call on the anchor, an element
 * inside it, or its message bubble (every path of `scrollBubbleIntoView`
 * ends in one). Never a scroll by position.
 *
 * Every `it.fails` waits for P1-17 (reason "46 P1-17"). Names: harness.tsx.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import {
  AGENT_A,
  BREADCRUMB_NAME,
  SESSION,
  TOOL_A,
  TOOL_OTHER,
  agentDetail,
  detail,
  hasHighlight,
  nestedGraph,
  pageTitle,
  renderPage,
  serve,
  sessionMessages,
  toolAnchorId,
  toolHash,
} from './harness'

afterEach(() => vi.restoreAllMocks())

function serveSession() {
  serve({
    conversations: [detail({ messages: sessionMessages() })],
    agents: [agentDetail(AGENT_A, { name: 'Plan the parser work', agent_description: 'Plan the parser work' })],
    graph: nestedGraph(),
  })
}

function spyScroll(): Element[] {
  const targets: Element[] = []
  vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
    targets.push(this)
  })
  return targets
}

async function anchor(toolUseId: string): Promise<HTMLElement> {
  let el: HTMLElement | null = null
  await waitFor(() => {
    el = document.getElementById(toolAnchorId(toolUseId))
    expect(el, `#${toolAnchorId(toolUseId)}`).not.toBeNull()
  })
  return el!
}

function scrolledTo(targets: Element[], el: HTMLElement): boolean {
  return targets.some((t) => t === el || t.contains(el) || el.contains(t))
}

describe('P1-17 the #tool-<id> anchor, with Show Tools off', () => {
  // 46 P1-17
  it.fails('shows the named call although Show Tools is off', async () => {
    serveSession()
    renderPage(`/conversations/${SESSION}${toolHash(TOOL_A)}`)
    await pageTitle()
    const showTools = screen.getByTestId('header-show-tools-checkbox') as HTMLInputElement
    expect(showTools.checked).toBe(false)
    const el = await anchor(TOOL_A)
    expect(el.textContent).toContain('Plan the parser work')
  })

  // 46 P1-17
  it.fails('scrolls to the call and highlights it', async () => {
    const targets = spyScroll()
    serveSession()
    renderPage(`/conversations/${SESSION}${toolHash(TOOL_A)}`)
    const el = await anchor(TOOL_A)
    await waitFor(() => expect(hasHighlight(el), 'the call is highlighted').toBe(true))
    await waitFor(() => expect(scrolledTo(targets, el), 'a scroll to the call').toBe(true))
  })

  it('shows no other tool call: Show Tools stays off for the rest', async () => {
    serveSession()
    renderPage(`/conversations/${SESSION}${toolHash(TOOL_A)}`)
    await pageTitle()
    await waitFor(() => expect(document.body.textContent).toContain('Done: the plan has three steps.'))
    expect(document.getElementById(toolAnchorId(TOOL_OTHER))).toBeNull()
    expect(document.body.textContent).not.toContain('ls src/other-tool-call')
    expect((screen.getByTestId('header-show-tools-checkbox') as HTMLInputElement).checked).toBe(false)
  })
})

describe('P1-17 the anchor with Show Tools on', () => {
  // 46 P1-17
  it.fails('every tool call carries its #tool-<id> anchor', async () => {
    serveSession()
    renderPage(`/conversations/${SESSION}`)
    await pageTitle()
    fireEvent.click(screen.getByTestId('header-show-tools-checkbox'))
    await anchor(TOOL_A)
    await anchor(TOOL_OTHER)
  })
})

describe('P1-17 back from the agent to its call (old H3)', () => {
  // 46 P1-17
  it.fails("the breadcrumb's caller link opens the session at the call, highlighted, with Show Tools off", async () => {
    const targets = spyScroll()
    serveSession()
    renderPage(`/conversations/${SESSION}/agents/${AGENT_A}`)
    await pageTitle()
    const nav = await screen.findByRole('navigation', { name: BREADCRUMB_NAME })
    const caller = await waitFor(() => {
      const a = within(nav)
        .getAllByRole('link')
        .find((x) => (x.getAttribute('href') ?? '').endsWith(toolHash(TOOL_A)))
      expect(a, 'a breadcrumb link to the call').toBeDefined()
      return a!
    })
    fireEvent.click(caller)
    const el = await anchor(TOOL_A)
    await waitFor(() => expect(hasHighlight(el)).toBe(true))
    await waitFor(() => expect(scrolledTo(targets, el)).toBe(true))
    expect((screen.getByTestId('header-show-tools-checkbox') as HTMLInputElement).checked).toBe(false)
  })
})
