/** Issue #46 P1-14: the graph and steps hooks, their keys, and the ?resolve= copy. */
import { describe, expect, it } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { useSubagentGraph } from '../../hooks/useSubagentGraph'
import { useSteps } from '../../hooks/useSteps'
import { invalidateAfterFetch, queryKeys } from '../../lib/queryClient'
import { MOCK_AGENT, MOCK_SESSION } from '../../mocks/subagents'

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  return { qc, wrapper }
}

describe('useSubagentGraph', () => {
  it('a ?resolve= answer also fills the session graph key, under the detail key', async () => {
    const { qc, wrapper } = setup()
    const { result } = renderHook(() => useSubagentGraph(MOCK_SESSION, MOCK_AGENT), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(qc.getQueryData(queryKeys.conversations.subagents(MOCK_SESSION))).toBe(result.current.data)
    expect(queryKeys.conversations.subagents(MOCK_SESSION).slice(0, 3)).toEqual(queryKeys.conversations.detail(MOCK_SESSION))
    // A fetch's invalidation refetches the open graph, which refreshes the copy.
    const before = qc.getQueryState(queryKeys.conversations.subagents(MOCK_SESSION))?.dataUpdatedAt ?? 0
    await new Promise((r) => setTimeout(r, 2))
    await invalidateAfterFetch(qc)
    expect(qc.getQueryState(queryKeys.conversations.subagents(MOCK_SESSION))?.dataUpdatedAt).toBeGreaterThan(before)
  })

  it('no session, no request', () => {
    const { wrapper } = setup()
    const { result } = renderHook(() => useSubagentGraph(null), { wrapper })
    expect(result.current.fetchStatus).toBe('idle')
  })
})

describe('useSteps', () => {
  it('an agent page sits under the agent key and asks for agent_id', async () => {
    const { wrapper } = setup()
    const { result } = renderHook(() => useSteps(MOCK_SESSION, MOCK_AGENT), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(result.current.data?.items[0].locator.agent_id).toBe(MOCK_AGENT)
    expect(queryKeys.conversations.steps(MOCK_SESSION, MOCK_AGENT, {}).slice(0, 5)).toEqual(
      queryKeys.conversations.agent(MOCK_SESSION, MOCK_AGENT),
    )
  })
})
