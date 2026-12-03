/**
 * Issue #46 P1-17, H3 unit parts: the agent route's header (plan §3 P1-17;
 * models.md §3.4; ui-words §2, §3, §4).
 *
 * - The invocation header: each invocation's outcome, the latest outcome,
 *   and "<k> of <n> invocations report usage" (old H3: 3 invocations, 2 with
 *   usage).
 * - An internal run's page is titled by its kind ("Compaction", "Side
 *   question"), not "Untitled".
 * - A ghost agent's page answers 200 and says "Transcript not on disk".
 * - "Show in Activity" in the Details row opens the Subagents tab on this
 *   conversation (activity-url.md), focused on the agent on an agent route.
 *
 * Every `it.fails` waits for P1-17 (reason "46 P1-17"). Names: harness.tsx.
 */
import { describe, expect, it } from 'vitest'
import { screen, waitFor, within } from '@testing-library/react'
import {
  AGENT_A,
  ASIDE,
  COMPACT,
  GHOST,
  SESSION,
  SHOW_IN_ACTIVITY,
  TOOL_A,
  TOOL_B,
  agentDetail,
  detail,
  detailsSection,
  invocation,
  pageTitle,
  renderPage,
  serve,
  sessionMessages,
  splitHref,
} from './harness'

const pageText = () => (document.body.textContent ?? '').replace(/\s+/g, ' ')

describe('P1-17 invocation header', () => {
  function serveResumed() {
    serve({
      conversations: [detail({ messages: sessionMessages() })],
      agents: [
        agentDetail(AGENT_A, {
          name: 'Plan the parser work',
          agent_description: 'Plan the parser work',
          invocations: [
            invocation({ tool_use_id: TOOL_A, outcome: 'completed', usage: { total_tokens: 1200, tool_uses: 3, duration_ms: 4000, source: 'tool_result' } }),
            invocation({ tool_use_id: TOOL_B, kind: 'message', outcome: 'killed', usage: { total_tokens: 800, tool_uses: 1, duration_ms: 900, source: 'task_notification' } }),
            invocation({ tool_use_id: 'toolu_01CCCCCCCCCCCCCCCCCCCCCC', kind: 'message', outcome: 'launched', usage: null }),
          ],
        }),
      ],
    })
    renderPage(`/conversations/${SESSION}/agents/${AGENT_A}`)
  }

  // 46 P1-17
  it.fails('shows "2 of 3 invocations report usage"', async () => {
    serveResumed()
    await pageTitle()
    await waitFor(() => expect(pageText()).toContain('2 of 3 invocations report usage'))
  })

  // 46 P1-17
  it.fails('shows each outcome, and the latest as "launched; completion not observed" (never "running")', async () => {
    serveResumed()
    await pageTitle()
    await waitFor(() => expect(pageText()).toContain('launched; completion not observed'))
    expect(pageText()).toContain('completed')
    expect(pageText()).toContain('killed')
    expect(pageText()).not.toMatch(/\brunning\b/)
  })
})

describe('P1-17 internal-run page', () => {
  // 46 P1-17
  it.fails.each([
    ['compact', COMPACT, 'Compaction'],
    ['aside_question', ASIDE, 'Side question'],
  ] as const)('an internal run (%s) is titled by its kind', async (kind, id, title) => {
    serve({
      conversations: [detail({ messages: sessionMessages() })],
      agents: [agentDetail(id, { name: '', is_internal: true, internal_kind: kind, transcript_state: 'present' })],
    })
    renderPage(`/conversations/${SESSION}/agents/${id}`)
    const h1 = await pageTitle()
    await waitFor(() => expect(h1.textContent?.trim()).toBe(title))
  })
})

describe('P1-17 ghost page', () => {
  // 46 P1-17
  it.fails('a ghost agent (200, transcript_state missing) says "Transcript not on disk"', async () => {
    serve({
      conversations: [detail({ messages: sessionMessages() })],
      agents: [
        agentDetail(GHOST, {
          name: 'Research topic A',
          agent_description: 'Research topic A',
          transcript_state: 'missing',
          messages: [],
          invocations: [invocation({ outcome: 'completed' })],
        }),
      ],
    })
    renderPage(`/conversations/${SESSION}/agents/${GHOST}`)
    const h1 = await pageTitle()
    expect(h1.textContent).toContain('Research topic A')
    await waitFor(() => expect(pageText()).toContain('Transcript not on disk'))
    // The recorded outcome stays (a missing transcript erases nothing).
    expect(pageText()).toContain('completed')
  })
})

describe('P1-17 "Show in Activity" in the Details row', () => {
  // 46 P1-17
  it.fails('on an agent route: the Subagents tab, centered on the session, focused on the agent', async () => {
    serve({
      conversations: [detail({ messages: sessionMessages() })],
      agents: [agentDetail(AGENT_A, { name: 'Plan the parser work' })],
    })
    renderPage(`/conversations/${SESSION}/agents/${AGENT_A}`)
    const details = await detailsSection()
    const a = await within(details).findByRole('link', { name: SHOW_IN_ACTIVITY })
    const { path, search } = splitHref(a)
    expect(path).toBe('/activity')
    expect(search.get('tab')).toBe('subagents')
    expect(search.get('center')).toBe(SESSION)
    expect(search.get('focus')).toBe(AGENT_A)
  })

  // 46 P1-17
  it.fails('on a session: the Subagents tab, centered on the session', async () => {
    serve({ conversations: [detail({ messages: sessionMessages() })] })
    renderPage(`/conversations/${SESSION}`)
    const details = await detailsSection()
    const a = await within(details).findByRole('link', { name: SHOW_IN_ACTIVITY })
    const { path, search } = splitHref(a)
    expect(path).toBe('/activity')
    expect(search.get('tab')).toBe('subagents')
    expect(search.get('center')).toBe(SESSION)
    expect(search.get('focus')).toBeNull()
  })

  it('the toolbar "Activity" button stays (not replaced by the Details action)', async () => {
    serve({ conversations: [detail({ messages: sessionMessages() })] })
    renderPage(`/conversations/${SESSION}`)
    await pageTitle()
    expect(await screen.findByTestId('conversation-activity-button')).toBeInTheDocument()
  })
})
