/**
 * Issue #46 P1-14 (plan §10, audit.md §1.3): the subagent graph query.
 *
 * - Its query key sits under the session's detail key
 *   (`['conversations', 'detail', <uuid>, ...]`), as the agent transcript key
 *   does, so `invalidateAfterFetch` refreshes it. The `['peers', ...]` key of
 *   the Messages tab shows the trap: it escapes that invalidation.
 * - A `?resolve=` response goes into the same cache entry, so the Tree, the
 *   Graph, and the breadcrumb (P1-17) read one copy: a view that showed the
 *   graph before shows the resolved graph after.
 *
 * Assumed hook shape (the contract names only the file,
 * `hooks/useSubagentGraph.ts`): `useSubagentGraph(uuid, resolve?)` returns a
 * React Query result. The module does not exist before P1-14, so it is loaded
 * inside each test; a static import would fail the whole file.
 */
import { describe, expect, it } from 'vitest'
import type { ReactNode } from 'react'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, type UseQueryResult } from '@tanstack/react-query'
import { http, HttpResponse } from 'msw'
import { server } from '../mocks/server'
import { invalidateAfterFetch, queryKeys } from '../../lib/queryClient'

const SESSION = '11111111-1111-4111-8111-111111111111'
const AGENT = 'a47f122549f03fce6'

type Graph = { session_uuid: string; agents: { id: string }[] }
type UseSubagentGraph = (uuid: string, resolve?: string | null) => UseQueryResult<Graph>

const HOOK_MODULE = '../../hooks/useSubagentGraph'

async function loadHook(): Promise<UseSubagentGraph> {
  const mod = (await import(/* @vite-ignore */ HOOK_MODULE)) as { useSubagentGraph: UseSubagentGraph }
  return mod.useSubagentGraph
}

function graph(agentIds: string[]): Graph & Record<string, unknown> {
  return {
    session_uuid: SESSION,
    source: 'CLAUDE_CODE',
    agents: agentIds.map((id) => ({ id, kind: 'agent', source: 'CLAUDE_CODE' })),
    workflows: [],
    edges: [],
    diagnostics: [],
  }
}

/** Serve the graph route; a request with `resolve` gets the agent, as P1-13 returns the newer graph. */
function serveGraph() {
  const calls: URL[] = []
  server.use(
    http.get('/api/conversations/:uuid/subagents', ({ request }) => {
      const url = new URL(request.url)
      calls.push(url)
      return HttpResponse.json(url.searchParams.get('resolve') ? graph([AGENT]) : graph([]))
    }),
  )
  return calls
}

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  )
  return { qc, wrapper }
}

const underDetailKey = (key: readonly unknown[]) => {
  const detail = queryKeys.conversations.detail(SESSION)
  return detail.every((part, i) => key[i] === part)
}

describe('subagent graph query (46 P1-14, plan §10)', () => {
  // 46 P1-14
  it.fails('calls the graph route of the session', async () => {
    const useSubagentGraph = await loadHook()
    const calls = serveGraph()
    const { wrapper } = setup()
    const { result } = renderHook(() => useSubagentGraph(SESSION), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    expect(calls[0].pathname).toBe(`/api/conversations/${SESSION}/subagents`)
    expect(result.current.data?.session_uuid).toBe(SESSION)
  })

  // 46 P1-14
  it.fails("its query key sits under the session's detail key", async () => {
    const useSubagentGraph = await loadHook()
    serveGraph()
    const { qc, wrapper } = setup()
    const { result } = renderHook(() => useSubagentGraph(SESSION), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    const keys = qc.getQueryCache().findAll().map((q) => q.queryKey)
    expect(keys.length).toBeGreaterThan(0)
    for (const key of keys) expect(underDetailKey(key), JSON.stringify(key)).toBe(true)
  })

  // 46 P1-14
  it.fails('invalidateAfterFetch refetches the graph', async () => {
    const useSubagentGraph = await loadHook()
    const calls = serveGraph()
    const { qc, wrapper } = setup()
    const { result } = renderHook(() => useSubagentGraph(SESSION), { wrapper })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    const before = calls.length
    await invalidateAfterFetch(qc)
    await waitFor(() => expect(calls.length).toBeGreaterThan(before))
  })

  // 46 P1-14
  it.fails('after a ?resolve= request, a view of the plain graph shows the resolved graph (one copy)', async () => {
    const useSubagentGraph = await loadHook()
    const calls = serveGraph()
    const { qc, wrapper } = setup()
    const plain = renderHook(() => useSubagentGraph(SESSION), { wrapper })
    await waitFor(() => expect(plain.result.current.isSuccess).toBe(true))
    expect(plain.result.current.data?.agents).toEqual([])

    const resolved = renderHook(() => useSubagentGraph(SESSION, AGENT), { wrapper })
    await waitFor(() => expect(resolved.result.current.data?.agents.map((a) => a.id)).toEqual([AGENT]))
    expect(calls.some((u) => u.searchParams.get('resolve') === AGENT)).toBe(true)

    await waitFor(() => expect(plain.result.current.data?.agents.map((a) => a.id)).toEqual([AGENT]))
    for (const key of qc.getQueryCache().findAll().map((q) => q.queryKey)) {
      expect(underDetailKey(key), JSON.stringify(key)).toBe(true)
    }
  })
})
