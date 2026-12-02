/**
 * Synthetic data and MSW handlers for the #46 routes (GET /{uuid}/subagents,
 * GET /{uuid}/steps), from the contract's examples (models.md §4.11, §4.14).
 * The backend routes come in P1-13; tests use these until then.
 */
import { http, HttpResponse } from 'msw'
import type { StepsPage, SubagentGraph, SubagentNode } from '@/lib/types'

export const MOCK_SESSION = '11111111-1111-4111-8111-111111111111'
export const MOCK_AGENT = 'a47f122549f03fce6'
export const MOCK_INTERNAL = 'acompact-5f3a9c'

function node(id: string, extra: Partial<SubagentNode>): SubagentNode {
  return {
    id,
    kind: 'agent',
    source: 'CLAUDE_CODE',
    locator: { session_uuid: MOCK_SESSION, agent_id: id, message_uuid: null },
    title: null,
    agent_type: null,
    description: null,
    model: null,
    internal_kind: null,
    caller_kind: 'session',
    caller_id: MOCK_SESSION,
    tool_use_id: null,
    link_quality: 'unresolved',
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

export function mockSubagentGraph(session = MOCK_SESSION): SubagentGraph {
  return {
    session_uuid: session,
    source: 'CLAUDE_CODE',
    agents: [
      node(MOCK_AGENT, {
        agent_type: 'general-purpose',
        description: 'List the files',
        tool_use_id: 'toolu_01AAAAAAAAAAAAAAAAAAAAAA',
        link_quality: 'exact',
      }),
      node(MOCK_INTERNAL, { kind: 'internal', internal_kind: 'compact', caller_kind: 'unknown', caller_id: null }),
    ],
    workflows: [],
    edges: [
      { kind: 'spawned', source: session, target: MOCK_AGENT, tool_use_id: 'toolu_01AAAAAAAAAAAAAAAAAAAAAA', message_uuid: 'm-0003' },
    ],
    diagnostics: [],
  }
}

export function mockStepsPage(session = MOCK_SESSION, agentId: string | null = MOCK_AGENT): StepsPage {
  return {
    items: [
      {
        locator: { session_uuid: session, agent_id: agentId, message_uuid: 'm-0102' },
        tool_use_id: 'toolu_01FFFFFFFFFFFFFFFFFFFFFF',
        position: 0,
        prompt_id: null,
        name: 'Bash',
        input_summary: 'ls src',
        target: null,
        parallel_group: 'msg_01GGGGGGGGGGGGGGGGGGGGGG',
        result_state: 'present',
        is_error: null,
        started_at: null,
        ended_at: null,
        elapsed_ms: null,
        turn_index: null,
        batch_size: null,
      },
    ],
    cursor_before: null,
    cursor_after: null,
    total_count: 1,
    aggregates: {
      calls_by_tool: { Bash: 1 },
      error_count: 0,
      tokens: {
        input_tokens: 1200,
        output_tokens: 340,
        cache_creation_input_tokens: 0,
        cache_read_input_tokens: 24398,
        total_tokens: 25938,
      },
    },
    coverage: { records: 1, records_with_usage: 1 },
    diagnostics: [],
  }
}

export const subagentHandlers = [
  http.get('/api/conversations/:uuid/subagents', ({ params }) => HttpResponse.json(mockSubagentGraph(String(params.uuid)))),
  http.get('/api/conversations/:uuid/steps', ({ params, request }) =>
    HttpResponse.json(mockStepsPage(String(params.uuid), new URL(request.url).searchParams.get('agent_id'))),
  ),
]
