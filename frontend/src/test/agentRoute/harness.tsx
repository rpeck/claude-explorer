/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module. */
/**
 * Synthetic data, MSW handlers, and render helpers for the P1-17 tests
 * (issue #46: the agent route view, the breadcrumb, the call anchor, and the
 * fork and continuation links). The data follows the contract types
 * (PLANS/contracts/46-phase1/models.md §3.4, §4.2, §4.6, §4.7, §4.11) and
 * the words of ui-words.md §3 and §4.
 *
 * The tests render the real ConversationPage at `/conversations/:uuid` and
 * `/conversations/:uuid/agents/:agentId`, so they do not depend on how the
 * coder splits the header into components.
 *
 * ASSUMED NAMES (the combine adapts them here, in one place):
 *   - The call anchor: an element with `id="tool-<tool_use_id>"`, reached
 *     through the URL hash `#tool-<tool_use_id>` (plan §10). `toolAnchorId`,
 *     `toolHash`.
 *   - The highlight on the anchor: the class `ring-yellow-400` (the
 *     existing `?highlight=` ring) or `data-highlighted="true"`, on the
 *     anchor or inside it. `HIGHLIGHT_SELECTOR`.
 *   - The breadcrumb: `<nav aria-label="Breadcrumb">` (as on main), one
 *     link per ancestor level, the current level not a link.
 *     `BREADCRUMB_NAME`.
 *   - A breadcrumb link to a caller opens the caller at the call to the
 *     next level: `<caller path>#tool-<the next level's tool_use_id>`.
 *   - A link to a fork point: `/conversations/<uuid>?highlight=<message_uuid>`
 *     (the app's existing "open at a message" URL); without a fork point,
 *     `/conversations/<uuid>`. `conversationHref`.
 *   - "Show in Activity": a link with that name inside the header's
 *     `<details>` (the Details row), built by `buildActivityHref`
 *     (activity-url.md): `tab=subagents`, `center=<session>`, and on an
 *     agent route `focus=<agent id>`.
 *   - The fork and continuation rows: a label element whose text is the
 *     ui-words label (an optional trailing colon allowed), with the link
 *     (named by the linked conversation's title) in the same row.
 */
import type { ReactNode } from 'react'
import { http, HttpResponse } from 'msw'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { render, waitFor, type RenderResult } from '@testing-library/react'
import { expect } from 'vitest'

import { server } from '../mocks/server'
import { serveApp } from '../sources/fakeRegistry'
import { SettingsProvider } from '@/contexts/SettingsContext'
import { SourceFilterProvider } from '@/contexts/SourceFilterContext'
import { SearchPanelProvider } from '@/contexts/SearchPanelContext'
import { SearchPinProvider } from '@/contexts/SearchPinContext'
import { KeyboardNavigationProvider } from '@/contexts/KeyboardNavigationContext'
import { FilterProvider } from '@/contexts/FilterContext'
import { BookmarkProvider } from '@/contexts/BookmarkContext'
import { FetchPipelineProvider } from '@/contexts/FetchPipelineContext'
import { ConversationPage } from '@/routes/ConversationPage'
import type {
  ContentBlock,
  ConversationDetail,
  ConversationLink,
  Invocation,
  Message,
  SubagentGraph,
  SubagentNode,
} from '@/lib/types'

// ---------------------------------------------------------------------------
// Assumed names (see the header comment).
// ---------------------------------------------------------------------------

export const toolAnchorId = (toolUseId: string) => `tool-${toolUseId}`
export const toolHash = (toolUseId: string) => `#${toolAnchorId(toolUseId)}`
export const HIGHLIGHT_SELECTOR = '.ring-yellow-400, [data-highlighted="true"]'
export const BREADCRUMB_NAME = 'Breadcrumb'
export const SHOW_IN_ACTIVITY = 'Show in Activity'

export function conversationHref(uuid: string, messageUuid: string | null = null): string {
  return messageUuid ? `/conversations/${uuid}?highlight=${messageUuid}` : `/conversations/${uuid}`
}

// ---------------------------------------------------------------------------
// Synthetic ids (models.md examples).
// ---------------------------------------------------------------------------

export const SESSION = '11111111-1111-4111-8111-111111111111'
export const AGENT_A = 'a47f122549f03fce6'
export const AGENT_B = 'b1c2d3e4f5a6b7c8d'
export const GHOST = 'a0b1c2d3e4f5a6b7c'
export const COMPACT = 'acompact-5f3a9c'
export const ASIDE = 'aside_question-7d1e2f'
export const TOOL_A = 'toolu_01AAAAAAAAAAAAAAAAAAAAAA'
export const TOOL_B = 'toolu_01BBBBBBBBBBBBBBBBBBBBBB'
export const TOOL_OTHER = 'toolu_01OOOOOOOOOOOOOOOOOOOOOO'
export const CC_FORK = '22222222-2222-4222-8222-222222222222'
export const CC_NEXT = '44444444-4444-4444-8444-444444444444'
export const CODEX_ROOT = '019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a01'
export const CODEX_FORK = '019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a0b'
export const CODEX_CHILD = '019a1b2c-3d4e-7f60-8a9b-0c1d2e3f4a0a'
export const CODEX_CALL = 'call_01'

// ---------------------------------------------------------------------------
// Data builders.
// ---------------------------------------------------------------------------

export function message(uuid: string, sender: 'human' | 'assistant', content: ContentBlock[]): Message {
  return {
    uuid,
    sender,
    text: content.filter((b) => b.type === 'text').map((b) => b.text).join('\n'),
    content,
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-20T10:00:00Z',
    truncated: false,
    parent_message_uuid: null,
    attachments: [],
    files: [],
  } as Message
}

export const text = (t: string): ContentBlock => ({ type: 'text', text: t })

export function invocation(over: Partial<Invocation> = {}): Invocation {
  return { tool_use_id: TOOL_A, prompt_id: null, kind: 'spawn', outcome: 'completed', usage: null, ...over }
}

/** An Agent call with a verified target (models.md §4.5). */
export function agentCall(toolUseId: string, agentId: string, description: string): ContentBlock {
  return {
    type: 'tool_use',
    name: 'Agent',
    id: toolUseId,
    input: { description, prompt: `Please: ${description}`, subagent_type: 'general-purpose' },
    subagent_ref: {
      agent_type: 'general-purpose',
      description,
      invocation: invocation({ tool_use_id: toolUseId }),
      agent_id: agentId,
      run_id: null,
      conversation_uuid: null,
    },
  }
}

export function bashCall(toolUseId: string, command: string): ContentBlock {
  return { type: 'tool_use', name: 'Bash', id: toolUseId, input: { command } }
}

export function toolResult(toolUseId: string, body: string): ContentBlock {
  return { type: 'tool_result', tool_use_id: toolUseId, content: [{ type: 'text', text: body }] } as ContentBlock
}

/** A session whose third message is the Agent call of AGENT_A, and a later Bash call. */
export function sessionMessages(): Message[] {
  return [
    message('m-0001', 'human', [text('Plan the parser work, please.')]),
    message('m-0002', 'assistant', [text('I will start an agent.')]),
    message('m-0003', 'assistant', [agentCall(TOOL_A, AGENT_A, 'Plan the parser work')]),
    message('m-0004', 'human', [toolResult(TOOL_A, 'The plan has three steps.')]),
    message('m-0005', 'assistant', [bashCall(TOOL_OTHER, 'ls src/other-tool-call')]),
    message('m-0006', 'human', [toolResult(TOOL_OTHER, 'parser.py')]),
    message('m-0007', 'assistant', [text('Done: the plan has three steps.')]),
  ]
}

export function detail(over: Partial<ConversationDetail> = {}): ConversationDetail {
  const messages = over.messages ?? []
  return {
    uuid: SESSION,
    name: 'Refactor the parser',
    summary: '',
    model: 'claude-opus-5-5',
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-20T11:30:00Z',
    is_starred: false,
    message_count: messages.length,
    human_message_count: messages.filter((m) => m.sender === 'human').length,
    has_branches: false,
    source: 'CLAUDE_CODE',
    project_path: '/home/fixture/parser',
    project_name: 'parser',
    git_branch: null,
    messages,
    current_leaf_message_uuid: messages.length > 0 ? messages[messages.length - 1].uuid : '',
    file_path: null,
    compact_markers: [],
    prelude_hidden_count: 0,
    sandbox_path: null,
    error: null,
    machine_id: null,
    machine_label: null,
    machine_labels: [],
    ...over,
  } as unknown as ConversationDetail
}

/** An agent transcript as the agent route serves it (`uuid` is the session's). */
export function agentDetail(agentId: string, over: Partial<ConversationDetail> = {}): ConversationDetail {
  return detail({
    name: `Agent ${agentId}`,
    agent_id: agentId,
    agent_description: null,
    messages: [message(`${agentId}-m1`, 'human', [text(`Prompt of ${agentId}`)])],
    ...over,
  })
}

export function link(uuid: string, title: string | null, messageUuid: string | null = null): ConversationLink {
  return { uuid, title, message_uuid: messageUuid }
}

export function node(id: string, over: Partial<SubagentNode> = {}): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: SESSION, agent_id: id, message_uuid: null },
    title: null,
    agent_type: 'general-purpose',
    description: null,
    model: null,
    internal_kind: null,
    caller_kind: 'session',
    caller_id: SESSION,
    tool_use_id: null,
    link_quality: 'exact',
    link_candidates: [],
    invocations: [],
    started_at: null,
    last_write_at: null,
    evidence: 'complete',
    transcript_state: 'present',
    workflow_run_id: null,
    workflow_phase: null,
    ...over,
  }
}

/** Session › A (called by the session through TOOL_A) › B (called by A through TOOL_B). */
export function nestedGraph(): SubagentGraph {
  return {
    session_uuid: SESSION,
    source: 'CLAUDE_CODE',
    agents: [
      node(AGENT_A, { description: 'Plan the parser work', tool_use_id: TOOL_A }),
      node(AGENT_B, {
        description: 'Count the tests',
        tool_use_id: TOOL_B,
        caller_kind: 'agent',
        caller_id: AGENT_A,
      }),
    ],
    workflows: [],
    edges: [
      { kind: 'spawned', source: SESSION, target: AGENT_A, tool_use_id: TOOL_A, message_uuid: 'm-0003' },
      { kind: 'spawned', source: AGENT_A, target: AGENT_B, tool_use_id: TOOL_B, message_uuid: `${AGENT_A}-m2` },
    ],
    diagnostics: [],
  }
}

/** A Codex tree: the root thread spawned CODEX_CHILD through CODEX_CALL. */
export function codexGraph(): SubagentGraph {
  return {
    session_uuid: CODEX_ROOT,
    source: 'CODEX',
    agents: [
      node(CODEX_CHILD, {
        source: 'CODEX',
        locator: { session_uuid: CODEX_CHILD, agent_id: null, message_uuid: null },
        title: 'Scout: callers of parse',
        agent_type: 'worker',
        tool_use_id: CODEX_CALL,
        caller_id: CODEX_ROOT,
      }),
    ],
    workflows: [],
    edges: [{ kind: 'spawned', source: CODEX_ROOT, target: CODEX_CHILD, tool_use_id: CODEX_CALL, message_uuid: 'c-0002' }],
    diagnostics: [],
  }
}

// ---------------------------------------------------------------------------
// MSW.
// ---------------------------------------------------------------------------

export interface Served {
  /** Every `resolve` value that the graph route got, with its uuid. */
  resolves: { uuid: string; resolve: string | null }[]
}

/**
 * Serve conversations (by uuid), agent transcripts (by `<session>/<agent>`),
 * and one graph for every graph request. Unknown details answer 404.
 */
export function serve(opts: {
  conversations: ConversationDetail[]
  agents?: ConversationDetail[]
  graph?: SubagentGraph
}): Served {
  serveApp({})
  const served: Served = { resolves: [] }
  const byUuid = new Map(opts.conversations.map((c) => [c.uuid, c]))
  const byAgent = new Map((opts.agents ?? []).map((a) => [`${a.uuid}/${a.agent_id}`, a]))
  const rows = opts.conversations.map(({ messages: _m, ...row }) => {
    void _m
    return row
  })
  server.use(
    http.get('/api/machines', () =>
      HttpResponse.json({ this_machine_id: null, machines: [], shared_archive_dir: null, shared_archive_block: null }),
    ),
    http.get('/api/conversations', () => HttpResponse.json(rows)),
    http.get('/api/conversations/:uuid', ({ params }) => {
      const c = byUuid.get(String(params.uuid))
      return c ? HttpResponse.json(c) : HttpResponse.json({ detail: 'not found' }, { status: 404 })
    }),
    http.get('/api/conversations/:uuid/tree', ({ params }) =>
      HttpResponse.json({ uuid: String(params.uuid), root_messages: [], active_path: [] }),
    ),
    http.get('/api/conversations/:uuid/subagents/:agentId', ({ params }) => {
      const a = byAgent.get(`${String(params.uuid)}/${String(params.agentId)}`)
      return a ? HttpResponse.json(a) : HttpResponse.json({ detail: 'not found' }, { status: 404 })
    }),
    http.get('/api/conversations/:uuid/subagents', ({ params, request }) => {
      served.resolves.push({ uuid: String(params.uuid), resolve: new URL(request.url).searchParams.get('resolve') })
      return HttpResponse.json(
        opts.graph ?? { session_uuid: String(params.uuid), source: 'CLAUDE_CODE', agents: [], workflows: [], edges: [], diagnostics: [] },
      )
    }),
  )
  return served
}

// ---------------------------------------------------------------------------
// Render.
// ---------------------------------------------------------------------------

function LocationProbe() {
  const loc = useLocation()
  // In attributes, not text, so it never matches a text query.
  return <div data-testid="location" data-path={loc.pathname} data-search={loc.search} data-hash={loc.hash} hidden />
}

export function currentLocation(): { path: string; search: string; hash: string } {
  const el = document.querySelector('[data-testid="location"]')
  return {
    path: el?.getAttribute('data-path') ?? '',
    search: el?.getAttribute('data-search') ?? '',
    hash: el?.getAttribute('data-hash') ?? '',
  }
}

/** Render the real ConversationPage at `path` (a session or an agent route, with an optional hash). */
export function renderPage(path: string): RenderResult {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })
  function Shell({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>
        <SettingsProvider>
          <SourceFilterProvider>
            <FilterProvider>
              <BookmarkProvider>
                <FetchPipelineProvider>
                  <MemoryRouter initialEntries={[path]}>
                    <SearchPinProvider>
                      <SearchPanelProvider>
                        <KeyboardNavigationProvider>{children}</KeyboardNavigationProvider>
                      </SearchPanelProvider>
                    </SearchPinProvider>
                    <LocationProbe />
                  </MemoryRouter>
                </FetchPipelineProvider>
              </BookmarkProvider>
            </FilterProvider>
          </SourceFilterProvider>
        </SettingsProvider>
      </QueryClientProvider>
    )
  }
  return render(
    <Shell>
      <Routes>
        <Route path="/conversations/:uuid" element={<ConversationPage />} />
        <Route path="/conversations/:uuid/agents/:agentId" element={<ConversationPage />} />
        <Route path="/activity" element={<div data-testid="activity-page" />} />
      </Routes>
    </Shell>,
  )
}

/** Wait until the page shows a conversation's title. */
export async function pageTitle(): Promise<HTMLElement> {
  let h1: HTMLElement | null = null
  await waitFor(() => {
    h1 = document.querySelector('h1')
    expect(h1, 'the page title').not.toBeNull()
  })
  return h1!
}

/** The header's Details (`<details>`), once the page has rendered. */
export async function detailsSection(): Promise<HTMLElement> {
  await pageTitle()
  const el = document.querySelector<HTMLElement>('header details')
  expect(el, 'the header Details').not.toBeNull()
  return el!
}

/** The href of an anchor, split into path, search, and hash. */
export function splitHref(a: Element): { path: string; search: URLSearchParams; hash: string } {
  const u = new URL(a.getAttribute('href') ?? '', 'http://x')
  return { path: u.pathname, search: u.searchParams, hash: u.hash }
}

/**
 * The link named `title` in the row whose label is `label` (ui-words §4).
 * Walks up from the label at most three levels to the row that holds the link.
 */
export function linkInRow(root: HTMLElement, label: string, title: string): HTMLAnchorElement {
  const re = new RegExp(`^\\s*${label}:?\\s*$`)
  const labels = Array.from(root.querySelectorAll<HTMLElement>('*')).filter(
    (el) => el.children.length === 0 && re.test(el.textContent ?? ''),
  )
  expect(labels.length, `a "${label}" label`).toBeGreaterThan(0)
  for (const lab of labels) {
    let row: HTMLElement | null = lab
    for (let i = 0; i < 3 && row; i++) {
      row = row.parentElement
      const a = Array.from(row?.querySelectorAll<HTMLAnchorElement>('a') ?? []).find(
        (x) => (x.textContent ?? '').trim() === title,
      )
      if (a) return a
    }
  }
  throw new Error(`no link "${title}" in the "${label}" row`)
}

export function hasHighlight(el: Element): boolean {
  return el.matches(HIGHLIGHT_SELECTOR) || el.querySelector(HIGHLIGHT_SELECTOR) !== null
}
