/**
 * Issue #46 P1-16: the message stream picks the agent block for a call with
 * `subagent_ref`, and the "Subagent finished" card for a row with
 * `task_notification` (plan §3 P1-16; old test case H2 unit part; audit.md:
 * MessageBubble chooses the card before the `notice_kind` branch).
 */
import { describe, expect, it } from 'vitest'
import { fireEvent, screen } from '@testing-library/react'
import { MessageBubble } from '@/components/message/MessageBubble'
import {
  AGENT,
  SESSION,
  agentBlock,
  agentPath,
  currentPath,
  message,
  notification,
  renderInApp,
  textOf,
} from './harness'

const RAW = 'Agent "List the files" completed (raw notice text, output file kept out)'

function noticeMessage(withNotification: boolean) {
  return message({
    text: RAW,
    content: [{ type: 'text', text: RAW }],
    notice_kind: 'task-notification',
    ...(withNotification ? { task_notification: notification() } : {}),
  })
}

describe('Agent calls in the message stream', () => {
  // 46 P1-16
  it.fails('a tool_use with subagent_ref renders the agent block, which links to the agent', () => {
    const msg = message({ uuid: 'm-0003', sender: 'assistant', content: [agentBlock()] })
    const { container } = renderInApp(<MessageBubble message={msg} conversationId={SESSION} conversationSource="CLAUDE_CODE" showToolCalls />)
    expect(textOf(container)).not.toContain('Tool: Agent')
    expect(textOf(container)).toContain('Research topic A and topic B')
    fireEvent.click(screen.getByText('Open agent'))
    expect(currentPath(container)).toBe(agentPath(SESSION, AGENT))
  })

  it('a tool_use without subagent_ref stays a plain tool block', () => {
    const plain = { ...agentBlock(), subagent_ref: undefined }
    const msg = message({ uuid: 'm-0003', sender: 'assistant', content: [plain] })
    const { container } = renderInApp(<MessageBubble message={msg} conversationId={SESSION} conversationSource="CLAUDE_CODE" showToolCalls />)
    expect(textOf(container)).toContain('Tool: Agent')
    expect(screen.queryByText('Open agent')).toBeNull()
  })
})

describe('"Subagent finished" card (H2 unit part)', () => {
  // 46 P1-16
  it.fails('a row with task_notification shows the card: status, summary, usage, "Open agent"', () => {
    const { container } = renderInApp(<MessageBubble message={noticeMessage(true)} conversationId={SESSION} conversationSource="CLAUDE_CODE" />)
    expect(screen.getByText('Subagent finished')).toBeInTheDocument()
    const text = textOf(container)
    expect(text).toContain('completed')
    expect(text).toContain('Agent "List the files" completed')
    expect(text).toContain('2 tools')
    expect(text).toContain('25.9k tokens')
    expect(screen.queryByTestId('notice-row')).toBeNull()
    expect(screen.queryByTestId('message-sender')).toBeNull()
    fireEvent.click(screen.getByText('Open agent'))
    expect(currentPath(container)).toBe(agentPath(SESSION, AGENT))
  })

  // 46 P1-16
  it.fails('"Raw" shows the source text, which stays hidden before', () => {
    renderInApp(<MessageBubble message={noticeMessage(true)} conversationId={SESSION} conversationSource="CLAUDE_CODE" />)
    expect(screen.getByText('Subagent finished')).toBeInTheDocument()
    expect(screen.queryByText(/raw notice text/)).toBeNull()
    fireEvent.click(screen.getByText('Raw'))
    expect(screen.getByText(/raw notice text/)).toBeInTheDocument()
  })

  // 46 P1-16
  it.fails('a killed agent with no usage shows "killed" and no 0 counters', () => {
    const msg = message({
      text: RAW,
      content: [{ type: 'text', text: RAW }],
      notice_kind: 'task-notification',
      task_notification: notification({ status: 'killed', summary: null, result: null, usage: null }),
    })
    const { container } = renderInApp(<MessageBubble message={msg} conversationId={SESSION} conversationSource="CLAUDE_CODE" />)
    expect(screen.getByText('Subagent finished')).toBeInTheDocument()
    expect(textOf(container)).toContain('killed')
    expect(textOf(container)).not.toMatch(/\b0 (tools|tokens)\b/)
  })

  // Holds today; P1-16 must keep it.
  it('a notice without task_notification stays a NoticeRow, never a "You" bubble', () => {
    renderInApp(<MessageBubble message={noticeMessage(false)} conversationId={SESSION} conversationSource="CLAUDE_CODE" />)
    expect(screen.getByTestId('notice-row')).toHaveAttribute('data-kind', 'task-notification')
    expect(screen.getByText('Task notification')).toBeInTheDocument()
    expect(screen.queryByText('Subagent finished')).toBeNull()
    expect(screen.queryByTestId('message-sender')).toBeNull()
    expect(screen.queryByText('You')).toBeNull()
  })
})
