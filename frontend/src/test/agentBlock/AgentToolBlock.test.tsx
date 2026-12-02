/**
 * Issue #46 P1-16: the agent block in the parent stream (plan §3 P1-16;
 * old test cases G1 block part, G11, H1 unit part). Words from
 * PLANS/contracts/46-phase1/ui-words.md. Every `it.fails` waits for P1-16:
 * the P1-14 skeleton renders nothing.
 */
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { http, HttpResponse } from 'msw'
import { fireEvent, screen, waitFor } from '@testing-library/react'
import { server } from '../mocks/server'
import { AgentToolBlock, type AgentToolBlockProps } from '@/components/message/blocks/AgentToolBlock'
import { mockStepsPage } from '@/mocks/subagents'
import { parseActivityUrl } from '@/lib/activityUrl'
import {
  AGENT,
  CODEX_CHILD,
  RUN_ID,
  SESSION,
  agentBlock,
  agentPath,
  codexSpawnBlock,
  currentPath,
  invocation,
  renderInApp,
  sendMessageBlock,
  textOf,
  usage,
  workflowBlock,
} from './harness'

// Assumed prop (harness.tsx): the paired tool result's text.
const Block = AgentToolBlock as (props: AgentToolBlockProps & { result?: string | null }) => ReactNode

function openAgent() {
  fireEvent.click(screen.getByText('Open agent'))
}

/** Open a folded section whose toggle names it, when there is one. */
function unfold(name: RegExp) {
  const toggle = screen.queryByRole('button', { name })
  if (toggle && toggle.getAttribute('aria-expanded') !== 'true') fireEvent.click(toggle)
}

describe('AgentToolBlock header (H1 unit part, G1)', () => {
  // 46 P1-16
  it.fails('shows type, description, tool count, duration, tokens, and outcome', () => {
    const { container } = renderInApp(<Block block={agentBlock()} sessionUuid={SESSION} />)
    const text = textOf(container)
    for (const part of ['Agent', 'general-purpose', 'Research topic A and topic B', '36 tools', '3m 48s', '99.6k tokens', 'completed']) {
      expect(text).toContain(part)
    }
  })

  // 46 P1-16
  it.fails('renders a Task call with the same facts as an Agent call', () => {
    const { container } = renderInApp(<Block block={agentBlock({ name: 'Task' })} sessionUuid={SESSION} />)
    const text = textOf(container)
    for (const part of ['general-purpose', 'Research topic A and topic B', '36 tools', '3m 48s', '99.6k tokens', 'completed']) {
      expect(text).toContain(part)
    }
    expect(screen.getByText('Open agent')).toBeInTheDocument()
  })

  // 46 P1-16
  it.fails('shows an unknown counter as "—", never 0', () => {
    const block = agentBlock({
      ref: { invocation: invocation({ usage: usage({ total_tokens: null, tool_uses: null, duration_ms: null }) }) },
    })
    const { container } = renderInApp(<Block block={block} sessionUuid={SESSION} />)
    const text = textOf(container)
    expect(text).toContain('—')
    expect(text).toContain('completed')
    expect(text).not.toMatch(/\b0 (tools|tokens)\b/)
    expect(text).not.toMatch(/\b0m 0s\b|\b0s\b/)
  })

  // 46 P1-16
  it.fails('shows a new raw outcome as its own text', () => {
    const block = agentBlock({ ref: { invocation: invocation({ outcome: 'future_state_x' }) } })
    const { container } = renderInApp(<Block block={block} sessionUuid={SESSION} />)
    expect(textOf(container)).toContain('future_state_x')
  })
})

describe('AgentToolBlock body (H1 unit part)', () => {
  // 46 P1-16
  it.fails('shows the prompt as Markdown', () => {
    const { container } = renderInApp(<Block block={agentBlock()} sessionUuid={SESSION} />)
    unfold(/prompt/i)
    expect(container.querySelector('h2')).toHaveTextContent('Plan')
    const items = [...container.querySelectorAll('li')].map((li) => li.textContent)
    expect(items).toEqual(['read topic A', 'read topic B'])
    expect(textOf(container)).not.toContain('## Plan')
  })

  // 46 P1-16
  it.fails('shows the result', () => {
    renderInApp(<Block block={agentBlock()} sessionUuid={SESSION} result="Topic A is done. Topic B needs a test." />)
    unfold(/result/i)
    expect(screen.getByText(/Topic A is done\. Topic B needs a test\./)).toBeInTheDocument()
  })

  // 46 P1-16
  it.fails('"Open agent" opens the agent route', () => {
    const { container } = renderInApp(<Block block={agentBlock()} sessionUuid={SESSION} />)
    openAgent()
    expect(currentPath(container)).toBe(agentPath(SESSION, AGENT))
  })

  // 46 P1-16
  it.fails('"Show steps" sends exactly one steps request, only when clicked, for this agent', async () => {
    const requests: URL[] = []
    server.use(
      http.get('/api/conversations/:uuid/steps', ({ params, request }) => {
        const url = new URL(request.url)
        requests.push(url)
        return HttpResponse.json(mockStepsPage(String(params.uuid), url.searchParams.get('agent_id')))
      }),
    )
    renderInApp(<Block block={agentBlock()} sessionUuid={SESSION} />)
    const button = screen.getByText('Show steps')
    await new Promise((r) => setTimeout(r, 20))
    expect(requests).toHaveLength(0)
    fireEvent.click(button)
    await screen.findByText(/ls src/)
    expect(screen.getByText(/Bash/)).toBeInTheDocument()
    expect(requests).toHaveLength(1)
    expect(requests[0].pathname).toBe(`/api/conversations/${SESSION}/steps`)
    expect(requests[0].searchParams.get('agent_id')).toBe(AGENT)
  })
})

describe('Weak evidence (G11)', () => {
  // 46 P1-16
  it.fails('an async call with no completion evidence shows the launch line', () => {
    const block = agentBlock({ ref: { invocation: invocation({ outcome: 'launched', usage: null }) } })
    const { container } = renderInApp(
      <Block block={block} sessionUuid={SESSION} result="Async agent launched successfully. agentId: a47f122549f03fce6" />,
    )
    const text = textOf(container)
    expect(text).toContain('launched; completion not observed')
    expect(text).not.toMatch(/running|completed/i)
    expect(screen.getByText('Open agent')).toBeInTheDocument()
  })

  // 46 P1-16
  it.fails('a ghost shows "Transcript not on disk" and keeps its recorded outcome', () => {
    const block = agentBlock({ ref: { transcript_state: 'missing' } })
    const { container } = renderInApp(<Block block={block} sessionUuid={SESSION} />)
    const text = textOf(container)
    expect(text).toContain('Transcript not on disk')
    expect(text).toContain('completed')
    expect(text).toContain('Research topic A and topic B')
  })

  // 46 P1-16
  it.fails('a call with no target shows its facts and no "Open agent" or "Show steps"', () => {
    const block = agentBlock({
      ref: { agent_id: null, invocation: invocation({ usage: usage({ tool_uses: 2 }) }) },
    })
    const { container } = renderInApp(<Block block={block} sessionUuid={SESSION} result="Old result text" />)
    unfold(/prompt/i)
    const text = textOf(container)
    expect(text).toContain('Research topic A and topic B')
    expect(text).toContain('completed')
    expect(text).toContain('2 tools')
    expect(text).toContain('read topic A')
    expect(screen.queryByText('Open agent')).toBeNull()
    expect(screen.queryByText('Show steps')).toBeNull()
  })
})

describe('Other agent calls', () => {
  // 46 P1-16
  it.fails('a SendMessage block names the call and opens the target agent', () => {
    const { container } = renderInApp(<Block block={sendMessageBlock()} sessionUuid={SESSION} />)
    expect(textOf(container)).toContain('SendMessage')
    expect(textOf(container)).toContain('launched; completion not observed')
    openAgent()
    expect(currentPath(container)).toBe(agentPath(SESSION, AGENT))
  })

  // 46 P1-16
  it.fails('a Workflow block links to its node in the Subagents tab, with no "Open agent"', () => {
    const { container } = renderInApp(<Block block={workflowBlock()} sessionUuid={SESSION} />)
    expect(textOf(container)).toContain('Workflow')
    expect(screen.queryByText('Open agent')).toBeNull()
    const link = container.querySelector<HTMLAnchorElement>('a[href^="/activity"]')
    expect(link).not.toBeNull()
    const href = new URL(link!.getAttribute('href')!, 'http://localhost')
    expect(parseActivityUrl(href.search)).toEqual({ tab: 'subagents', center: SESSION, scope: null, focus: RUN_ID })
  })

  // 46 P1-16
  it.fails('a Codex spawn_agent block shows "launched", never "running", and opens the child thread', () => {
    const { container } = renderInApp(<Block block={codexSpawnBlock()} sessionUuid={SESSION} />)
    unfold(/prompt/i)
    const text = textOf(container)
    expect(text).toContain('worker')
    expect(text).toContain('launched; completion not observed')
    expect(text).not.toMatch(/running/i)
    expect(container.querySelector('strong')).toHaveTextContent('tests')
    openAgent()
    expect(currentPath(container)).toBe(`/conversations/${CODEX_CHILD}`)
  })

  // 46 P1-16
  it.fails('an isFork agent shows a "forked" badge', () => {
    const { container } = renderInApp(<Block block={agentBlock({ ref: { is_fork: true } })} sessionUuid={SESSION} />)
    expect(screen.getByText('forked')).toBeInTheDocument()
    expect(textOf(container)).toContain('Research topic A and topic B')
  })

  it('a plain agent has no "forked" badge', () => {
    renderInApp(<Block block={agentBlock()} sessionUuid={SESSION} />)
    expect(screen.queryByText('forked')).toBeNull()
  })
})

describe('Never "running" (G11)', () => {
  // A guard that also holds for the skeleton; P1-16 must keep it.
  it('no outcome renders the word "running"', async () => {
    for (const outcome of ['launched', 'completed', 'unknown']) {
      const { container, unmount } = renderInApp(
        <Block block={agentBlock({ ref: { invocation: invocation({ outcome }) } })} sessionUuid={SESSION} />,
      )
      await waitFor(() => expect(textOf(container)).not.toMatch(/\brunning\b/i))
      unmount()
    }
  })
})
