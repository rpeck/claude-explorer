/**
 * Issue #46 P1-17, the coder's own tests: the agent route's breadcrumb and
 * invocation header, the internal-run and ghost pages, "Show in Activity",
 * the fork and continuation rows (FK5, both sources), and the `#tool-<id>`
 * anchor with its reveal while Show Tools is off.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { ConversationHeader } from '../../components/conversation/ConversationHeader'
import { MessageBubble } from '../../components/message/MessageBubble'
import { SearchPinProvider } from '../../contexts/SearchPinContext'
import { SettingsProvider } from '../../contexts/SettingsContext'
import { BookmarkProvider } from '../../contexts/BookmarkContext'
import { ConversationLightboxProvider } from '../../contexts/ConversationLightboxContext'
import type { ConversationDetail, Message, SubagentGraph, SubagentNode } from '../../lib/types'

vi.mock('@/lib/errorToast', () => ({ errorToast: vi.fn() }))

const S = '11111111-1111-4111-8111-111111111111'
const A = 'a47f122549f03fce6'
const B = 'b1c2d3e4f5a6b7c8d'
const RUN = 'wf-run-1'
const W = 'c0ffee0000000000a'

function node(id: string, extra: Partial<SubagentNode> = {}): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: S, agent_id: id, message_uuid: null },
    title: null,
    agent_type: null,
    description: null,
    model: null,
    internal_kind: null,
    caller_kind: 'session',
    caller_id: S,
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
    ...extra,
  }
}

const GRAPH: SubagentGraph = {
  session_uuid: S,
  source: 'CLAUDE_CODE',
  agents: [node(A, { description: 'Agent A' }), node(B, { description: 'Agent B' }), node(W, { kind: 'workflow' })],
  workflows: [{ run_id: RUN, name: 'review', summary: null, tool_use_id: 'toolu_wf', agent_ids: [W] }],
  edges: [
    { kind: 'spawned', source: S, target: A, tool_use_id: 'toolu_a', message_uuid: 'm-1' },
    { kind: 'spawned', source: A, target: B, tool_use_id: 'toolu_b', message_uuid: 'm-2' },
    { kind: 'messaged', source: S, target: B, tool_use_id: 'toolu_msg', message_uuid: 'm-3' },
    { kind: 'spawned', source: S, target: RUN, tool_use_id: 'toolu_wf', message_uuid: 'm-4' },
    { kind: 'member', source: RUN, target: W, tool_use_id: null, message_uuid: null },
  ],
  diagnostics: [],
}

const graphRequests: string[] = []

beforeEach(() => {
  graphRequests.length = 0
  server.use(
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.patch('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.get('/api/bookmarks', () => HttpResponse.json({ bookmarks: [] })),
    http.get('/api/conversations/:uuid/subagents', ({ request }) => {
      graphRequests.push(request.url)
      return HttpResponse.json(GRAPH)
    }),
  )
})

function detail(extra: Partial<ConversationDetail> = {}): ConversationDetail {
  return {
    uuid: S,
    name: 'Refactor the parser',
    source: 'CLAUDE_CODE',
    model: 'claude-sonnet-5-5',
    created_at: '2026-11-24T10:00:00Z',
    updated_at: '2026-11-24T10:00:00Z',
    message_count: 2,
    has_branches: false,
    messages: [],
    compact_markers: [],
    prelude_hidden_count: 0,
    file_path: null,
    project_path: '/home/fixture/proj',
    git_branch: null,
    sandbox_path: null,
    error: null,
    ...extra,
  } as unknown as ConversationDetail
}

function wrap(ui: React.ReactNode) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <SettingsProvider>
        <MemoryRouter>
          <SearchPinProvider>{ui}</SearchPinProvider>
        </MemoryRouter>
      </SettingsProvider>
    </QueryClientProvider>,
  )
}

const header = (c: ConversationDetail) => wrap(<ConversationHeader conversation={c} onOpenTree={vi.fn()} />)
const hrefs = (el: HTMLElement) => within(el).queryAllByRole('link').map((a) => a.getAttribute('href'))

describe('AgentBreadcrumb (H3 unit parts)', () => {
  it('shows one link per level, each opening the caller at the call', async () => {
    header(detail({ agent_id: B, agent_description: 'Agent B' }))
    const nav = screen.getByRole('navigation', { name: 'Breadcrumb' })
    await waitFor(() => expect(within(nav).getAllByRole('link')).toHaveLength(2))
    expect(nav).toHaveTextContent('Session›Agent A›Agent B')
    expect(hrefs(nav)).toEqual([`/conversations/${S}?tool=toolu_a`, `/conversations/${S}/agents/${A}?tool=toolu_b`])
    expect(graphRequests[0]).toContain(`/conversations/${S}/subagents?resolve=${B}`)
  })

  it('a workflow level opens the Subagents tab with the run in focus', async () => {
    header(detail({ agent_id: W, agent_description: 'Workflow agent' }))
    const nav = screen.getByRole('navigation', { name: 'Breadcrumb' })
    await waitFor(() => expect(nav).toHaveTextContent('Session›Workflow: review›Workflow agent'))
    const wf = within(nav).getByRole('link', { name: 'Workflow: review' })
    expect(wf.getAttribute('href')).toContain(`focus=${RUN}`)
    expect(wf.getAttribute('href')).toContain('tab=subagents')
  })

  it('before the graph answers, or with no ancestry, an agent shows "Session › <label>"', async () => {
    server.use(http.get('/api/conversations/:uuid/subagents', () => HttpResponse.json({}, { status: 404 })))
    header(detail({ agent_id: 'a0000000000000000', agent_description: null }))
    const nav = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(nav).toHaveTextContent('Session›a0000000000000000')
    expect(hrefs(nav)).toEqual([`/conversations/${S}`])
  })

  it('a Codex thread with a parent shows the breadcrumb from its root; with no ancestry, none', async () => {
    const root = '019a0000-0000-7000-8000-000000000001'
    const child = '019a0000-0000-7000-8000-000000000002'
    const codexNode = node(child, { source: 'CODEX', locator: { session_uuid: child, agent_id: null, message_uuid: null }, title: 'Scout' })
    server.use(
      http.get('/api/conversations/:uuid/subagents', () =>
        HttpResponse.json({
          ...GRAPH,
          session_uuid: root,
          source: 'CODEX',
          agents: [codexNode],
          workflows: [],
          edges: [{ kind: 'spawned', source: root, target: child, tool_use_id: 'call_1', message_uuid: null }],
        }),
      ),
    )
    header(detail({ uuid: child, source: 'CODEX', name: 'Scout', parent_uuid: root }))
    const nav = await screen.findByRole('navigation', { name: 'Breadcrumb' })
    expect(nav).toHaveTextContent('Session›Scout')
    expect(hrefs(nav)).toEqual([`/conversations/${root}?tool=call_1`])
  })

  it('a Codex fork (no topology parent) shows no breadcrumb', async () => {
    server.use(
      http.get('/api/conversations/:uuid/subagents', ({ request }) => {
        graphRequests.push(request.url)
        return HttpResponse.json({ ...GRAPH, edges: [] })
      }),
    )
    header(detail({ source: 'CODEX', parent_uuid: '019a0000-0000-7000-8000-000000000009' }))
    await waitFor(() => expect(graphRequests).toHaveLength(1))
    expect(screen.queryByRole('navigation', { name: 'Breadcrumb' })).toBeNull()
  })
})

describe('Invocation header', () => {
  it('shows the latest outcome, the totals, and "<k> of <n> invocations report usage"', async () => {
    const usage = (t: number) => ({ total_tokens: t, tool_uses: 2, duration_ms: 1000, source: 'tool_result' as const })
    header(
      detail({
        agent_id: B,
        agent_description: 'Agent B',
        invocations: [
          { tool_use_id: 'toolu_b', prompt_id: null, kind: 'spawn', outcome: 'completed', usage: usage(1000) },
          { tool_use_id: 'toolu_msg', prompt_id: null, kind: 'message', outcome: 'completed', usage: usage(500) },
          { tool_use_id: 'toolu_x', prompt_id: null, kind: 'message', outcome: 'launched', usage: null },
        ],
      }),
    )
    expect(screen.getByTestId('agent-route-outcome')).toHaveTextContent('launched; completion not observed')
    expect(screen.getByTestId('agent-route-usage')).toHaveTextContent('4 tools · 2s · 1.5k tokens')
    expect(screen.getByTestId('agent-route-coverage')).toHaveTextContent('2 of 3 invocations report usage')
    const items = screen.getAllByTestId('agent-route-invocation')
    expect(items).toHaveLength(3)
    // Each invocation opens its own call, in the transcript that made it.
    await waitFor(() => expect(hrefs(items[1])).toEqual([`/conversations/${S}?tool=toolu_msg`]))
    expect(hrefs(items[0])).toEqual([`/conversations/${S}/agents/${A}?tool=toolu_b`])
    expect(hrefs(items[2])).toEqual([])
  })

  it('a session has no invocation header', () => {
    header(detail())
    expect(screen.queryByTestId('agent-invocations')).toBeNull()
  })
})

describe('Internal-run and ghost pages, Show in Activity', () => {
  it('an internal run is titled by its kind', () => {
    header(detail({ agent_id: 'aside_question-1a2b', is_internal: true, internal_kind: 'aside_question', name: 'x' }))
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Side question')
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Side question')
  })

  it('a ghost says "Transcript not on disk"', () => {
    header(detail({ agent_id: A, transcript_state: 'missing' }))
    expect(screen.getByTestId('transcript-missing')).toHaveTextContent('Transcript not on disk')
  })

  it('"Show in Activity" opens the Subagents tab focused on the agent', () => {
    header(detail({ agent_id: A }))
    const link = screen.getByTestId('details-show-in-activity')
    expect(link).toHaveTextContent('Show in Activity')
    const href = new URL(link.getAttribute('href')!, 'http://x')
    expect(href.pathname).toBe('/activity')
    expect(href.searchParams.get('tab')).toBe('subagents')
    expect(href.searchParams.get('center')).toBe(S)
    expect(href.searchParams.get('focus')).toBe(A)
  })

  it('a session page has "Show in Activity" with no focus, and no ghost line', () => {
    header(detail())
    const link = screen.getByTestId('details-show-in-activity')
    expect(link.getAttribute('href')).not.toContain('focus=')
    expect(screen.queryByTestId('transcript-missing')).toBeNull()
  })

  it('a Desktop conversation has no "Show in Activity" (no Activity for that source)', () => {
    header(detail({ source: 'CLAUDE_AI' }))
    expect(screen.queryByTestId('details-show-in-activity')).toBeNull()
  })
})

describe('Fork and continuation links (FK5)', () => {
  const SRC = '22222222-2222-4222-8222-222222222222'
  const FORK = '55555555-5555-4555-8555-555555555555'

  it.each(['CLAUDE_CODE', 'CODEX'] as const)('%s: "Forked from" and "Forks" open the other conversation', (source) => {
    header(
      detail({
        source,
        fork_of: { uuid: SRC, title: 'The source', message_uuid: 'm-0012' },
        forks: [{ uuid: FORK, title: null, message_uuid: null }],
      }),
    )
    const of = screen.getByTestId('fork-of-row')
    expect(of).toHaveTextContent('Forked from')
    expect(hrefs(of)).toEqual([`/conversations/${SRC}?highlight=m-0012`])
    const forks = screen.getByTestId('forks-row')
    expect(forks).toHaveTextContent(`Forks${FORK}`)
    expect(hrefs(forks)).toEqual([`/conversations/${FORK}`])
  })

  it('"Continued from" and "Continued in" link both ways, and never say fork', () => {
    header(
      detail({
        continued_from: { uuid: SRC, title: 'Part 1', message_uuid: null },
        continued_in: { uuid: FORK, title: 'Part 3', message_uuid: null },
      }),
    )
    expect(screen.getByTestId('continued-from-row')).toHaveTextContent('Continued fromPart 1')
    expect(screen.getByTestId('continued-in-row')).toHaveTextContent('Continued inPart 3')
    expect(screen.queryByTestId('fork-of-row')).toBeNull()
    expect(screen.queryByText(/fork/i)).toBeNull()
  })

  it('with fork_of or forks, the old Codex "Parent:" and "Forks and subagents:" rows are gone (H7)', () => {
    header(detail({ source: 'CODEX', parent_uuid: SRC, child_uuids: [FORK], forks: [] }))
    expect(screen.queryByText('Parent:')).toBeNull()
    expect(screen.queryByText('Forks and subagents:')).toBeNull()
  })

  it('without fork_of and forks (before P1-29), the old Codex rows keep the links', () => {
    header(detail({ source: 'CODEX', parent_uuid: SRC, child_uuids: [FORK] }))
    expect(screen.getByTestId('codex-parent-row')).toBeInTheDocument()
    expect(screen.getByTestId('codex-children-row')).toBeInTheDocument()
  })
})

describe('The #tool-<id> anchor and its reveal', () => {
  const message: Message = {
    uuid: 'm-1',
    sender: 'assistant',
    text: '',
    content: [{ type: 'tool_use', id: 'toolu_a', name: 'Bash', input: { command: 'ls' } }],
    created_at: '2026-11-24T10:00:00Z',
    updated_at: '2026-11-24T10:00:00Z',
    truncated: false,
    parent_message_uuid: null,
    attachments: [],
  } as unknown as Message

  const bubble = (props: { showToolCalls: boolean; revealToolUseId?: string | null }) =>
    wrap(
      <BookmarkProvider>
        <ConversationLightboxProvider messages={[message]}>
          <MessageBubble message={message} conversationId={S} conversationSource="CLAUDE_CODE" {...props} />
        </ConversationLightboxProvider>
      </BookmarkProvider>,
    )

  it('with Show Tools off, the linked call shows, expanded, with the anchor and the highlight', () => {
    const { container } = bubble({ showToolCalls: false, revealToolUseId: 'toolu_a' })
    const anchor = container.querySelector('#tool-toolu_a')
    expect(anchor).not.toBeNull()
    expect(anchor).toHaveAttribute('data-tool-reveal')
    expect(anchor).toHaveClass('ring-yellow-400')
    expect(anchor).toHaveTextContent('"command": "ls"')
  })

  it('with Show Tools off and no link, the call stays hidden', () => {
    const { container } = bubble({ showToolCalls: false })
    expect(container.querySelector('#tool-toolu_a')).toBeNull()
  })

  it('with Show Tools on, every call has its anchor and none is highlighted', () => {
    const { container } = bubble({ showToolCalls: true })
    const anchor = container.querySelector('#tool-toolu_a')
    expect(anchor).toHaveAttribute('data-tool-use-id', 'toolu_a')
    expect(anchor).not.toHaveAttribute('data-tool-reveal')
  })
})
