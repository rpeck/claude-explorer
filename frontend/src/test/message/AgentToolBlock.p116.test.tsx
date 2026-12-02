/** Issue #46 P1-16, the coder's own checks: the agent block, its words, and the "Subagent finished" card. */
import { describe, expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import { fireEvent, render, screen, waitFor } from '../utils'
import { server } from '../mocks/server'
import { MessageBubble } from '../../components/message/MessageBubble'
import { AgentToolBlock } from '../../components/message/blocks/AgentToolBlock'
import { formatDuration, formatTokens, outcomeWords } from '../../components/message/blocks/agentFormat'
import { MOCK_AGENT, MOCK_SESSION, mockStepsPage } from '../../mocks/subagents'
import type { ContentBlock, Message, SubagentRef } from '../../lib/types'

function ref(extra: Partial<SubagentRef> = {}): SubagentRef {
  return {
    agent_type: 'general-purpose',
    description: 'Research topic A and topic B',
    invocation: {
      tool_use_id: 'toolu_01',
      prompt_id: null,
      kind: 'spawn',
      outcome: 'completed',
      usage: { total_tokens: 99_600, tool_uses: 36, duration_ms: 228_000, source: 'tool_result' },
    },
    agent_id: MOCK_AGENT,
    run_id: null,
    conversation_uuid: null,
    ...extra,
  }
}

function block(name: string, r: SubagentRef | undefined, input: unknown = { prompt: '# Plan\n\n- one\n- two' }): ContentBlock {
  return { type: 'tool_use', name, id: 'toolu_01', input, subagent_ref: r }
}

describe('agentFormat', () => {
  it('formats counters, and an unknown one is "—"', () => {
    expect(formatTokens(99_600)).toBe('99.6k')
    expect(formatTokens(1000)).toBe('1k')
    expect(formatTokens(512)).toBe('512')
    expect(formatTokens(1_250_000)).toBe('1.3M')
    expect(formatTokens(null)).toBe('—')
    expect(formatDuration(228_000)).toBe('3m 48s')
    expect(formatDuration(3_720_000)).toBe('1h 2m')
    expect(formatDuration(null)).toBe('—')
    expect(outcomeWords('launched')).toBe('launched; completion not observed')
    expect(outcomeWords('future_state_x')).toBe('future_state_x')
  })
})

describe('AgentToolBlock', () => {
  it('Agent and Task get the same header; the prompt is Markdown; Raw input is folded', () => {
    const header = 'Agent · general-purpose · Research topic A and topic B · 36 tools · 3m 48s · 99.6k tokens · completed'
    for (const name of ['Agent', 'Task']) {
      const { unmount, container } = render(<AgentToolBlock block={block(name, ref())} sessionUuid={MOCK_SESSION} />)
      expect(screen.getByTestId('agent-block-header').textContent).toBe(header)
      expect(container.querySelector('ul li')).not.toBeNull()
      expect(screen.queryByTestId('agent-raw-input')).toBeNull()
      expect(screen.getByRole('link', { name: 'Open agent' }).getAttribute('href')).toBe(
        `/conversations/${MOCK_SESSION}/agents/${MOCK_AGENT}`,
      )
      unmount()
    }
  })

  it('a launched call with no usage shows "—" and the C7 words; no target, no actions', () => {
    const r = ref({ agent_id: null, invocation: { tool_use_id: 't', prompt_id: null, kind: 'spawn', outcome: 'launched', usage: null } })
    render(<AgentToolBlock block={block('Agent', r)} sessionUuid={MOCK_SESSION} />)
    const text = screen.getByTestId('agent-block-header').textContent ?? ''
    expect(text).toContain('— tools · — · — tokens · launched; completion not observed')
    expect(text).not.toMatch(/running|0 tools/)
    expect(screen.queryByText('Open agent')).toBeNull()
    expect(screen.queryByText('Show steps')).toBeNull()
  })

  it('"Show steps" sends one request, only on click, with this agent', async () => {
    const seen: (string | null)[] = []
    server.use(
      http.get('/api/conversations/:uuid/steps', ({ request }) => {
        const agent = new URL(request.url).searchParams.get('agent_id')
        seen.push(agent)
        return HttpResponse.json({ ...mockStepsPage(MOCK_SESSION, agent), diagnostics: [{ code: 'ghost_agent', detail: null, node_id: agent }] })
      }),
    )
    render(<AgentToolBlock block={block('Agent', ref({ is_fork: true }))} sessionUuid={MOCK_SESSION} />)
    expect(screen.getByTestId('agent-forked-badge').textContent).toBe('forked')
    await new Promise((r) => setTimeout(r, 20))
    expect(seen).toEqual([])
    fireEvent.click(screen.getByText('Show steps'))
    await waitFor(() => expect(screen.getAllByTestId('agent-step')).toHaveLength(1))
    expect(seen).toEqual([MOCK_AGENT])
    expect(screen.getByTestId('agent-ghost').textContent).toBe('Transcript not on disk')
    expect(screen.getByTestId('agent-outcome').textContent).toBe('completed')
  })

  it('a Codex spawn_agent opens the child thread', () => {
    const child = '33333333-3333-4333-8333-333333333333'
    render(<AgentToolBlock block={block('spawn_agent', ref({ agent_id: null, conversation_uuid: child }))} sessionUuid={MOCK_SESSION} />)
    expect(screen.getByRole('link', { name: 'Open agent' }).getAttribute('href')).toBe(`/conversations/${child}`)
  })

  it('a Workflow opens the Subagents tab with the run in focus', () => {
    render(
      <AgentToolBlock
        block={block('Workflow', ref({ agent_id: null, run_id: 'wf-run-1' }), { workflow: 'review', description: 'Review it' })}
        sessionUuid={MOCK_SESSION}
      />,
    )
    expect(screen.getByTestId('agent-block-header').textContent).toBe('Workflow: review · general-purpose · Research topic A and topic B · completed')
    expect(screen.getByRole('link', { name: 'Show in Activity' }).getAttribute('href')).toBe(
      `/activity?tab=subagents&center=${MOCK_SESSION}&focus=wf-run-1`,
    )
  })
})

function noticeMessage(extra: Partial<Message>): Message {
  return {
    uuid: 'm-0004',
    sender: 'human',
    text: 'Agent "List the files" completed',
    content: [{ type: 'text', text: 'Agent "List the files" completed' }],
    created_at: '2026-11-20T10:00:05Z',
    updated_at: '2026-11-20T10:00:05Z',
    notice_kind: 'task-notification',
    ...extra,
  } as Message
}

describe('Subagent finished card', () => {
  it('a known notification is the card; an unknown one stays a notice', () => {
    const tn = { task_id: MOCK_AGENT, tool_use_id: 'toolu_01', status: 'killed', summary: 'Stopped', result: null, usage: null }
    const { unmount } = render(<MessageBubble message={noticeMessage({ task_notification: tn })} conversationId={MOCK_SESSION} />)
    expect(screen.getByText('Subagent finished')).toBeTruthy()
    expect(screen.queryByTestId('notice-row')).toBeNull()
    expect(screen.getByRole('link', { name: 'Open agent' }).getAttribute('href')).toBe(`/conversations/${MOCK_SESSION}/agents/${MOCK_AGENT}`)
    expect(screen.queryByText('Agent "List the files" completed')).toBeNull()
    fireEvent.click(screen.getByText('Raw'))
    expect(screen.getByText('Agent "List the files" completed')).toBeTruthy()
    unmount()
    render(<MessageBubble message={noticeMessage({})} conversationId={MOCK_SESSION} />)
    expect(screen.getByTestId('notice-row')).toBeTruthy()
    expect(screen.queryByText('Subagent finished')).toBeNull()
  })
})
