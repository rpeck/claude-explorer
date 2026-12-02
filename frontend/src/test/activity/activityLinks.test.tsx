/**
 * Issue #46 P1-14 (AT2, U-h): the links into `/activity` from the Conversation
 * Pane (PLANS/contracts/46-phase1/activity-url.md §3, §4).
 *
 * - Every link copies the sidebar's list parameters (`project` or `path`, `q`,
 *   `title`, `filterMode`, `pin`) from `window.location`. The scope pin writes
 *   `?pin=` with `history.replaceState` (SearchPinContext), which the router
 *   does not see; so these tests set the pin AFTER the first render, as a user
 *   does, and then click.
 * - The toolbar "Activity" button on a session route opens the last tab used
 *   (U-h); with no stored value, Messages. On an agent route it opens
 *   `tab=subagents&focus=<agentId>`.
 * - `PeerSessionsRow` opens Messages, as on `main`.
 *
 * Each test reads where the click went (window.location), not the href, so
 * it does not depend on how the link is built.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { Route, Routes } from 'react-router'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { render, screen, userEvent, waitFor } from '../utils'
import { ConversationToolbar } from '../../components/conversation/ConversationToolbar'
import { PeerSessionsRow } from '../../components/conversation/PeerSessionsRow'
import type { ConversationDetail } from '../../lib/types'

vi.mock('@/lib/errorToast', () => ({ errorToast: vi.fn() }))

const SESSION = '11111111-1111-4111-8111-111111111111'
const PEER = '22222222-2222-4222-8222-222222222222'
const AGENT = 'a47f122549f03fce6'
const LIST_KEYS = ['project', 'path', 'q', 'title', 'filterMode', 'pin'] as const
// The value SearchPinContext writes for a project pin.
const PIN = `project:${encodeURIComponent('/home/fixture/orchestra')}`

beforeEach(() => {
  window.localStorage?.clear?.()
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.patch('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.put('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    // BookmarkProvider (in the shared test providers) loads them on mount.
    http.get('/api/bookmarks', () => HttpResponse.json({ bookmarks: [] })),
  )
})

/** Put the list parameters in the URL; the router renders that URL. */
function startAt(pathname: string, list: Record<string, string>) {
  const url = new URL(pathname, window.location.origin)
  for (const [k, v] of Object.entries(list)) url.searchParams.set(k, v)
  window.history.replaceState(null, '', url.pathname + url.search)
}

/** Set the pin the way SearchPinContext does: replaceState, no router event. */
function pinWithReplaceState() {
  const url = new URL(window.location.href)
  url.searchParams.set('pin', PIN)
  window.history.replaceState(window.history.state, '', url.toString())
}

function landedOnActivity(): URLSearchParams {
  expect(window.location.pathname).toBe('/activity')
  return new URLSearchParams(window.location.search)
}

function expectListParams(target: URLSearchParams, source: Record<string, string>) {
  for (const k of LIST_KEYS) expect(target.get(k), `list parameter ${k}`).toBe(source[k] ?? null)
}

function toolbarProps() {
  return {
    showToolCalls: false,
    setShowToolCalls: vi.fn(),
    markPendingRecenter: vi.fn(),
    expandAllTools: false,
    handleToggleExpandAll: vi.fn(),
    isExpandPending: false,
    conversationSource: 'CLAUDE_CODE' as const,
    handleForceRefetch: vi.fn(),
    isRefetching: false,
    hasCompactMarkers: false,
    hideCompactMarkers: false,
    setHideCompactMarkers: vi.fn(),
    copiedAll: false,
    handleCopyAll: vi.fn(),
    setMarkdownDialogOpen: vi.fn(),
    handleExportPdf: vi.fn(),
    isExportingPdf: false,
  }
}

function renderToolbar() {
  const toolbar = <ConversationToolbar {...toolbarProps()} />
  return render(
    <Routes>
      <Route path="/conversations/:uuid" element={toolbar} />
      <Route path="/conversations/:uuid/agents/:agentId" element={toolbar} />
      <Route path="/activity" element={<div data-testid="activity-landing" />} />
    </Routes>,
  )
}

async function clickActivityButton() {
  await userEvent.setup().click(await screen.findByTestId('conversation-activity-button'))
  await screen.findByTestId('activity-landing')
}

describe('toolbar "Activity" button (AT2, U-h)', () => {
  // 46 P1-14
  it.fails('on a session, it keeps the list parameters, also a replaceState pin, and opens Messages the first time', async () => {
    const list = { project: 'orchestra', q: 'parser', title: 'Orch*', filterMode: 'glob' }
    startAt(`/conversations/${SESSION}`, list)
    renderToolbar()
    await screen.findByTestId('conversation-activity-button')
    pinWithReplaceState()
    await clickActivityButton()
    const target = landedOnActivity()
    expect(target.get('center')).toBe(SESSION)
    expect([null, 'messages']).toContain(target.get('tab'))
    expectListParams(target, { ...list, pin: PIN })
  })

  // 46 P1-14
  it.fails('a path filter goes with it, not a project', async () => {
    const list = { path: '/home/fixture/orchestra', filterMode: 'regex', title: '^Orch' }
    startAt(`/conversations/${SESSION}`, list)
    renderToolbar()
    await clickActivityButton()
    const target = landedOnActivity()
    expect(target.get('center')).toBe(SESSION)
    expectListParams(target, list)
  })

  // 46 P1-14
  it.fails('on an agent transcript, it opens tab=subagents with focus=<agentId> and the list parameters', async () => {
    const list = { project: 'orchestra', q: 'parser' }
    startAt(`/conversations/${SESSION}/agents/${AGENT}`, list)
    renderToolbar()
    await screen.findByTestId('conversation-activity-button')
    pinWithReplaceState()
    await clickActivityButton()
    const target = landedOnActivity()
    expect(target.get('tab')).toBe('subagents')
    expect(target.get('center')).toBe(SESSION)
    expect(target.get('focus')).toBe(AGENT)
    expectListParams(target, { ...list, pin: PIN })
  })

  it('without list parameters the session link carries only the center (and maybe the tab)', async () => {
    startAt(`/conversations/${SESSION}`, {})
    renderToolbar()
    await clickActivityButton()
    const target = landedOnActivity()
    expect(target.get('center')).toBe(SESSION)
    for (const k of LIST_KEYS) expect(target.get(k)).toBeNull()
  })
})

function peerConversation(): ConversationDetail {
  return {
    uuid: SESSION,
    name: 'Coordinator',
    source: 'CLAUDE_CODE',
    created_at: '2026-11-24T10:00:00Z',
    updated_at: '2026-11-24T10:00:00Z',
    message_count: 0,
    messages: [],
    peers: [{ conversation_uuid: PEER, name: 'fixture-peer', title: 'Peer', link_state: 'linked' }],
  } as unknown as ConversationDetail
}

describe('PeerSessionsRow "Open in Messages tab" (AT2)', () => {
  function renderRow() {
    return render(
      <Routes>
        <Route path="/conversations/:uuid" element={<PeerSessionsRow conversation={peerConversation()} />} />
        <Route path="/activity" element={<div data-testid="activity-landing" />} />
      </Routes>,
    )
  }

  // 46 P1-14
  it.fails('keeps the list parameters, also a replaceState pin, and opens Messages', async () => {
    const list = { project: 'orchestra', q: 'parser', title: 'Orch*', filterMode: 'glob' }
    startAt(`/conversations/${SESSION}`, list)
    renderRow()
    await screen.findByTestId('peer-sessions-open-activity')
    pinWithReplaceState()
    await userEvent.setup().click(screen.getByTestId('peer-sessions-open-activity'))
    await screen.findByTestId('activity-landing')
    const target = landedOnActivity()
    expect(target.get('center')).toBe(SESSION)
    expect([null, 'messages']).toContain(target.get('tab'))
    expectListParams(target, { ...list, pin: PIN })
  })

  it('without list parameters it opens /activity?center=<uuid> (as on main)', async () => {
    startAt(`/conversations/${SESSION}`, {})
    renderRow()
    await userEvent.setup().click(await screen.findByTestId('peer-sessions-open-activity'))
    await waitFor(() => expect(window.location.pathname).toBe('/activity'))
    const target = landedOnActivity()
    expect(target.get('center')).toBe(SESSION)
    expect([null, 'messages']).toContain(target.get('tab'))
  })
})
