/* eslint-disable react-refresh/only-export-components -- safe: test helper module, not a component module. */
/**
 * Synthetic data and render helpers for the P1-16 tests (issue #46): the
 * agent block and the "Subagent finished" card. The data follows the contract
 * types (PLANS/contracts/46-phase1/models.md §3.1, §3.2, §4.1 to §4.5).
 *
 * Assumed, not in models.md (the contract has no field for them yet):
 * - `subagent_ref.transcript_state: 'missing'` marks a ghost agent;
 * - `subagent_ref.is_fork: true` marks an `isFork` agent (plan §10 U-m);
 * - `AgentToolBlock` takes an optional `result` prop: the text of the paired
 *   tool result ("the agent's final report, if the files hold it").
 */
import type { ReactElement, ReactNode } from 'react'
import { render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, useLocation } from 'react-router'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { BookmarkProvider } from '@/contexts/BookmarkContext'
import { MOCK_AGENT, MOCK_SESSION } from '@/mocks/subagents'
import type {
  ContentBlock,
  Invocation,
  InvocationUsage,
  Message,
  SubagentRef,
  TaskNotification,
  TranscriptState,
} from '@/lib/types'

export const SESSION = MOCK_SESSION
export const AGENT = MOCK_AGENT
export const CODEX_CHILD = '33333333-3333-4333-8333-333333333333'
export const RUN_ID = 'wf_46000001-0a1'
export const TOOL_USE_ID = 'toolu_01AAAAAAAAAAAAAAAAAAAAAA'

/** The ref with the two assumed fields (see the file comment). */
export type AssumedRef = SubagentRef & { transcript_state?: TranscriptState; is_fork?: boolean }

export function usage(over: Partial<InvocationUsage> = {}): InvocationUsage {
  return { total_tokens: 99_612, tool_uses: 36, duration_ms: 228_000, source: 'tool_result', ...over }
}

export function invocation(over: Partial<Invocation> = {}): Invocation {
  return { tool_use_id: TOOL_USE_ID, prompt_id: null, kind: 'spawn', outcome: 'completed', usage: usage(), ...over }
}

export const PROMPT = '## Plan\n\n- read topic A\n- read topic B'

/** An Agent call with a verified target: the old H1 example (synthetic description). */
export function agentBlock(
  opts: { name?: string; input?: Record<string, unknown>; ref?: Partial<AssumedRef>; id?: string } = {},
): ContentBlock {
  const ref: AssumedRef = {
    agent_type: 'general-purpose',
    description: 'Research topic A and topic B',
    invocation: invocation(),
    agent_id: AGENT,
    run_id: null,
    conversation_uuid: null,
    ...opts.ref,
  }
  return {
    type: 'tool_use',
    name: opts.name ?? 'Agent',
    id: opts.id ?? TOOL_USE_ID,
    input: opts.input ?? {
      description: 'Research topic A and topic B',
      prompt: PROMPT,
      subagent_type: 'general-purpose',
    },
    subagent_ref: ref,
  }
}

export function sendMessageBlock(): ContentBlock {
  return agentBlock({
    name: 'SendMessage',
    id: 'toolu_01BBBBBBBBBBBBBBBBBBBBBB',
    input: { to: AGENT, message: 'Also check topic C.' },
    ref: {
      agent_type: 'general-purpose',
      description: 'Research topic A and topic B',
      invocation: invocation({ tool_use_id: 'toolu_01BBBBBBBBBBBBBBBBBBBBBB', kind: 'message', outcome: 'launched', usage: null }),
    },
  })
}

export function workflowBlock(): ContentBlock {
  return agentBlock({
    name: 'Workflow',
    id: 'toolu_01CCCCCCCCCCCCCCCCCCCCCC',
    input: { name: 'review-pipeline', script: 'phase("lint")' },
    ref: {
      agent_type: null,
      description: 'review-pipeline',
      invocation: invocation({ tool_use_id: 'toolu_01CCCCCCCCCCCCCCCCCCCCCC', outcome: 'completed', usage: null }),
      agent_id: null,
      run_id: RUN_ID,
    },
  })
}

/** A Codex `spawn_agent` call (projection.py `_collab_agent_tool_call`; models.md §4.5 example). */
export function codexSpawnBlock(): ContentBlock {
  return agentBlock({
    name: 'spawn_agent',
    id: 'call_01',
    input: { prompt: 'Count the **tests** in src.', receiver_thread_ids: [CODEX_CHILD], model: 'gpt-5.5' },
    ref: {
      agent_type: 'worker',
      description: null,
      invocation: invocation({ tool_use_id: 'call_01', outcome: 'launched', usage: null }),
      agent_id: null,
      conversation_uuid: CODEX_CHILD,
    },
  })
}

export function message(over: Partial<Message>): Message {
  return {
    uuid: 'm-0004',
    sender: 'human',
    text: '',
    content: [],
    created_at: '2026-11-20T10:00:05Z',
    updated_at: '2026-11-20T10:00:05Z',
    truncated: false,
    parent_message_uuid: 'm-0003',
    attachments: [],
    files: [],
    ...over,
  }
}

export function notification(over: Partial<TaskNotification> = {}): TaskNotification {
  return {
    task_id: AGENT,
    tool_use_id: TOOL_USE_ID,
    status: 'completed',
    summary: 'Agent "List the files" completed',
    result: 'Two files: app.py, util.py',
    usage: { total_tokens: 25_938, tool_uses: 2, duration_ms: 1497, source: 'task_notification' },
    ...over,
  }
}

/** The route of an agent transcript (App.tsx). */
export const agentPath = (session: string, agentId: string) => `/conversations/${session}/agents/${agentId}`

function LocationProbe() {
  const loc = useLocation()
  // In an attribute, not in text, so it never matches a text query.
  return <div data-testid="location" data-path={loc.pathname} data-search={loc.search} hidden />
}

export function currentPath(container: HTMLElement): string {
  return container.querySelector('[data-testid="location"]')?.getAttribute('data-path') ?? ''
}

/** The rendered text without the location probe. */
export function textOf(container: HTMLElement): string {
  return (container.textContent ?? '').replace(/\s+/g, ' ')
}

/** Stub the routes that the providers call, so MSW never errors. */
export function installQuietHandlers() {
  server.use(
    http.get('/api/bookmarks', () => HttpResponse.json([])),
    http.get('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
    http.patch('/api/preferences', () => HttpResponse.json({ version: 1, data: {} })),
  )
}

export function renderInApp(ui: ReactElement, path = `/conversations/${SESSION}`) {
  installQuietHandlers()
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={qc}>
        <BookmarkProvider>
          <MemoryRouter initialEntries={[path]}>
            {children}
            <LocationProbe />
          </MemoryRouter>
        </BookmarkProvider>
      </QueryClientProvider>
    )
  }
  return render(ui, { wrapper: Wrapper })
}
