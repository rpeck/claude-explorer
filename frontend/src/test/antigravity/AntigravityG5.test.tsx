/**
 * #170 G5: Antigravity subagents in the header and the agent block (G5 brief;
 * UX.md §19 "The call in the parent session", "The agent page", §23).
 *
 *   - "Show in Activity" in the "Conversation ID:" row, like every source but
 *     Claude Desktop. A child (a conversation with `parent_uuid`) opens the
 *     Subagents tab focused on itself, as a Codex child thread does.
 *   - A child has the breadcrumb above its title, built from its root's graph,
 *     as a Codex subagent thread has.
 *   - The `invoke_subagent` block with a `subagent_ref` is an agent block that
 *     opens the child; its description is the call's `Role`, and its body
 *     shows the prompt (the call's `Prompt` argument).
 *
 * Synthetic data only.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { ConversationHeader } from '../../components/conversation/ConversationHeader'
import { AgentToolBlock } from '../../components/message/blocks/AgentToolBlock'
import { SearchPinProvider } from '../../contexts/SearchPinContext'
import { SettingsProvider } from '../../contexts/SettingsContext'
import type { ContentBlock, ConversationDetail, SubagentGraph, SubagentNode, SubagentRef } from '../../lib/types'
import { antigravityDetail, setAntigravityRegistry } from './antigravityHelpers'

vi.mock('@/lib/errorToast', () => ({ errorToast: vi.fn() }))

const ROOT = 'a6000000-0000-4000-8000-000000000105'
const CHILD = 'a6000000-0000-4000-8000-000000000106'
const CALL = 'step-1-0'
const TASK = 'Count the files in the garden folder and report the number to me.'

function node(id: string, extra: Partial<SubagentNode> = {}): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'ANTIGRAVITY',
    locator: { session_uuid: id, agent_id: null, message_uuid: null },
    title: null,
    agent_type: null,
    description: null,
    model: null,
    internal_kind: null,
    caller_kind: 'session',
    caller_id: ROOT,
    tool_use_id: CALL,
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
  } as SubagentNode
}

const GRAPH = {
  session_uuid: ROOT,
  source: 'ANTIGRAVITY',
  agents: [node(CHILD, { title: 'Seed Counter run', description: 'Seed Counter' })],
  workflows: [],
  edges: [{ kind: 'spawned', source: ROOT, target: CHILD, tool_use_id: CALL, message_uuid: null }],
  diagnostics: [],
} as unknown as SubagentGraph

const graphRequests: string[] = []

beforeEach(() => {
  setAntigravityRegistry()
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

function header(overrides: Record<string, unknown> = {}) {
  const conversation = antigravityDetail(overrides) as unknown as ConversationDetail
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <SettingsProvider>
        <MemoryRouter>
          <SearchPinProvider>
            <ConversationHeader conversation={conversation} onOpenTree={vi.fn()} />
          </SearchPinProvider>
        </MemoryRouter>
      </SettingsProvider>
    </QueryClientProvider>,
  )
}

const hrefs = (el: HTMLElement) => within(el).queryAllByRole('link').map((a) => a.getAttribute('href'))

/** The "Conversation ID:" row of the Details. */
function idRow(): HTMLElement {
  return screen.getByText('Conversation ID:').parentElement as HTMLElement
}

function activityHref(): URL {
  const link = within(idRow()).getByTestId('details-show-in-activity')
  expect(link).toHaveTextContent('Show in Activity')
  return new URL(link.getAttribute('href')!, 'http://x')
}

describe('Antigravity Details: "Show in Activity"', () => {
  it('a root conversation: the Subagents tab, centered on it, with no focus', () => {
    header({ uuid: ROOT, parent_uuid: null })
    const href = activityHref()
    expect(href.pathname).toBe('/activity')
    expect(href.searchParams.get('tab')).toBe('subagents')
    expect(href.searchParams.get('center')).toBe(ROOT)
    expect(href.searchParams.get('focus')).toBeNull()
  })

  it('a child conversation: the Subagents tab, centered and focused on the child', () => {
    header({ uuid: CHILD, parent_uuid: ROOT })
    const href = activityHref()
    expect(href.searchParams.get('tab')).toBe('subagents')
    expect(href.searchParams.get('center')).toBe(CHILD)
    expect(href.searchParams.get('focus')).toBe(CHILD)
  })

  it('one link only, in the "Conversation ID:" row (no "Session ID:" row comes back)', () => {
    header({ uuid: ROOT })
    expect(screen.queryAllByTestId('details-show-in-activity').length).toBeLessThanOrEqual(1)
    expect(screen.queryByText('Session ID:')).toBeNull()
  })
})

describe('Antigravity child: the breadcrumb', () => {
  it('a child shows "Session › <title>", and the level opens the root at the call', async () => {
    header({ uuid: CHILD, name: 'Seed Counter run', parent_uuid: ROOT })
    const nav = await screen.findByRole('navigation', { name: 'Breadcrumb' })
    expect(nav).toHaveTextContent('Session›Seed Counter run')
    expect(hrefs(nav)).toEqual([`/conversations/${ROOT}?tool=${CALL}`])
  })

  it('a root conversation shows no breadcrumb', async () => {
    header({ uuid: ROOT, parent_uuid: null })
    await screen.findByRole('heading', { level: 1 })
    expect(screen.queryByRole('navigation', { name: 'Breadcrumb' })).toBeNull()
  })

  it('the Codex rule stays: a Codex child still asks for its graph (guards the mock)', async () => {
    header({ uuid: CHILD, source: 'CODEX', name: 'Scout', parent_uuid: ROOT })
    await waitFor(() => expect(graphRequests.length).toBeGreaterThan(0))
    expect(await screen.findByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('Session›Scout')
  })
})

describe('The invoke_subagent agent block', () => {
  const ref: SubagentRef = {
    agent_type: null,
    description: 'Seed Counter',
    invocation: null,
    agent_id: null,
    run_id: null,
    conversation_uuid: CHILD,
  }
  const block: ContentBlock = {
    type: 'tool_use',
    name: 'invoke_subagent',
    id: CALL,
    input: { Prompt: TASK, Role: 'Seed Counter', TypeName: 'self' },
    subagent_ref: ref,
  }

  function renderBlock() {
    return render(
      <MemoryRouter>
        <AgentToolBlock block={block} sessionUuid={ROOT} />
      </MemoryRouter>,
    )
  }

  it('is an agent block whose description is the Role, and "Open agent" opens the child', () => {
    renderBlock()
    expect(screen.getByTestId('agent-block')).toHaveAttribute('data-tool-name', 'invoke_subagent')
    const head = screen.getByTestId('agent-block-header').textContent ?? ''
    expect(head.startsWith('Agent · Seed Counter')).toBe(true)
    expect(head).not.toMatch(/running/)
    expect(screen.getByRole('link', { name: 'Open agent' }).getAttribute('href')).toBe(`/conversations/${CHILD}`)
  })

  it('the body shows the call\'s Prompt', () => {
    renderBlock()
    expect(within(screen.getByTestId('agent-block')).getByText(TASK)).toBeInTheDocument()
  })
})
