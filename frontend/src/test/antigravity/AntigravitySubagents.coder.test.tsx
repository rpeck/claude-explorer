/**
 * #170 G5, the coder's checks of the frontend items (UX.md §16, §19):
 *   - "Show in Activity" in the "Conversation ID:" row; on a child it focuses the child.
 *   - A child conversation (with `parent_uuid`) gets the breadcrumb above its title.
 *   - The agent block of an `invoke_subagent` call shows its `Prompt` and opens the child.
 */
import { createElement, type ComponentType, type ReactNode } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { server } from '../mocks/server'
import { serveApp } from '../sources/fakeRegistry'
import { parseActivityUrl } from '@/lib/activityUrl'
import { AgentToolBlock } from '@/components/message/blocks/AgentToolBlock'
import { agentBlock, currentPath, invocation, renderInApp, textOf } from '../agentBlock/harness'
import {
  CONVERSATION_ID,
  antigravityDetail,
  clearLocalStorage,
  importModule,
  setAntigravityRegistry,
} from './antigravityHelpers'

const PARENT = 'a6000000-0000-4000-8000-000000000105'
const CHILD = 'a6000000-0000-4000-8000-000000000106'

async function renderHeader(conversation: Record<string, unknown>) {
  const { AppProviders } = await importModule<{ AppProviders: ComponentType<{ children: ReactNode }> }>(
    '@/test/sources/harness',
  )
  const { ConversationHeader } = await importModule<{ ConversationHeader: ComponentType<Record<string, unknown>> }>(
    '@/components/conversation/ConversationHeader',
  )
  serveApp({})
  const view = render(
    createElement(AppProviders, null, createElement(ConversationHeader, { conversation, onOpenTree: vi.fn() })),
  )
  await screen.findByRole('heading', { level: 1 })
  return view
}

function activityTarget(): ReturnType<typeof parseActivityUrl> {
  const link = screen.getByTestId('details-show-in-activity')
  return parseActivityUrl(new URL(link.getAttribute('href')!, 'http://localhost').search)
}

beforeEach(() => {
  clearLocalStorage()
  setAntigravityRegistry()
})

describe('Antigravity Details: Show in Activity (G5)', () => {
  it('a root conversation opens the Subagents tab centered on itself', async () => {
    await renderHeader(antigravityDetail())
    expect(activityTarget()).toEqual({ tab: 'subagents', center: CONVERSATION_ID, scope: null, focus: null })
  })

  it('a child conversation focuses itself', async () => {
    server.use(http.get(`/api/conversations/${CHILD}/subagents`, () => HttpResponse.json({ error: 'x' }, { status: 404 })))
    await renderHeader(antigravityDetail({ uuid: CHILD, parent_uuid: PARENT }))
    expect(activityTarget()).toEqual({ tab: 'subagents', center: CHILD, scope: null, focus: CHILD })
  })
})

describe('Antigravity child: the breadcrumb (G5)', () => {
  it('shows "Session" above the title once the graph names the parent', async () => {
    const graph = {
      session_uuid: PARENT,
      source: 'ANTIGRAVITY',
      agents: [{
        id: CHILD, kind: 'agent', source: 'ANTIGRAVITY', locator: { session_uuid: CHILD, agent_id: null, message_uuid: null },
        title: 'Seed Counter', agent_type: 'self', description: 'Seed Counter', caller_kind: 'session', caller_id: PARENT,
        tool_use_id: 'step-1-0', link_quality: 'exact', link_candidates: [], invocations: [], evidence: 'complete',
        transcript_state: 'present',
      }],
      workflows: [],
      edges: [{ kind: 'spawned', source: PARENT, target: CHILD, tool_use_id: 'step-1-0', message_uuid: null }],
      diagnostics: [],
    }
    server.use(http.get(`/api/conversations/${CHILD}/subagents`, () => HttpResponse.json(graph)))
    await renderHeader(antigravityDetail({ uuid: CHILD, name: 'Seed Counter', parent_uuid: PARENT }))
    const crumb = await screen.findByTestId('agent-breadcrumb')
    expect(crumb).toHaveTextContent('Session')
  })

  it('a root has no breadcrumb', async () => {
    await renderHeader(antigravityDetail())
    expect(screen.queryByTestId('agent-breadcrumb')).toBeNull()
  })
})

describe('Antigravity invoke_subagent agent block (G5)', () => {
  it('shows the Prompt, the Role, "launched", and opens the child conversation', () => {
    const block = agentBlock({
      name: 'invoke_subagent',
      id: 'step-1-0',
      input: { Prompt: 'Count the **files** here.', Role: 'Seed Counter', TypeName: 'self' },
      ref: {
        agent_type: 'self',
        description: 'Seed Counter',
        invocation: invocation({ tool_use_id: 'step-1-0', outcome: 'launched', usage: null }),
        agent_id: null,
        conversation_uuid: CHILD,
      },
    })
    const { container } = renderInApp(<AgentToolBlock block={block} sessionUuid={PARENT} />, `/conversations/${PARENT}`)
    const text = textOf(container)
    expect(text).toContain('Seed Counter')
    expect(text).toContain('launched; completion not observed')
    expect(container.querySelector('strong')).toHaveTextContent('files')
    fireEvent.click(screen.getByText('Open agent'))
    expect(currentPath(container)).toBe(`/conversations/${CHILD}`)
  })
})
