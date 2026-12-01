/**
 * Issue #46 Phase 1, P1-01 delivery 1: the frontend contract types.
 *
 * The same fixed names as backend/tests/test_46_contract_models.py: the new
 * types, the node kinds, the edge kinds, and the new optional fields.
 *
 * The checks are compile-time (`tsc -b` in scripts/check.py): a missing type
 * or field fails the build. The namespace import makes each missing name fail
 * on its own line only.
 */
import { describe, expect, expectTypeOf, it } from 'vitest'
import type * as T from '../../lib/types'

const SESSION = '5a6e0000-0000-4000-8000-000000000046'
const AGENT = 'a46c0de'

type NodeKind = 'agent' | 'workflow' | 'internal' | 'fork' | 'continued' | 'ghost'
// §9 M1: "messaged" is the SendMessage edge; "continued" is the continued-in link.
type EdgeKind = 'spawned' | 'member' | 'messaged' | 'forked' | 'continued'

const NODE_KINDS: readonly NodeKind[] = ['agent', 'workflow', 'internal', 'fork', 'continued', 'ghost']
const EDGE_KINDS: readonly EdgeKind[] = ['spawned', 'member', 'messaged', 'forked', 'continued']

describe('46 P1-01 contract types', () => {
  it('declares every new type', () => {
    expectTypeOf<T.SubagentGraph>().toBeObject()
    expectTypeOf<T.SubagentNode>().toBeObject()
    expectTypeOf<T.WorkflowNode>().toBeObject()
    expectTypeOf<T.SubagentEdge>().toBeObject()
    expectTypeOf<T.Invocation>().toBeObject()
    expectTypeOf<T.Step>().toBeObject()
    expectTypeOf<T.StepsPage>().toBeObject()
  })

  it('node kinds and edge kinds are exactly the brief sets', () => {
    expectTypeOf<T.SubagentNode['kind']>().toEqualTypeOf<NodeKind>()
    expectTypeOf<T.SubagentEdge['kind']>().toEqualTypeOf<EdgeKind>()
    expect(new Set(NODE_KINDS).size).toBe(6)
    expect(new Set(EDGE_KINDS).size).toBe(5)
  })

  it('a node has a source and a locator; a Codex or fork node has agent_id null', () => {
    expectTypeOf<'CLAUDE_CODE' | 'CODEX'>().toExtend<T.SubagentNode['source']>()
    const agentLocator = { session_uuid: SESSION, agent_id: AGENT }
    const conversationLocator = { session_uuid: SESSION, agent_id: null }
    expectTypeOf(agentLocator).toExtend<T.SubagentNode['locator']>()
    expectTypeOf(conversationLocator).toExtend<T.SubagentNode['locator']>()
    expect(JSON.parse(JSON.stringify(conversationLocator))).toEqual({ session_uuid: SESSION, agent_id: null })
  })

  it('an edge example (the old plan §4.4 fields) fits SubagentEdge', () => {
    const edge = {
      kind: 'spawned',
      source: SESSION,
      target: AGENT,
      tool_use_id: 'toolu_46',
      message_uuid: null,
    } satisfies T.SubagentEdge
    expect(JSON.parse(JSON.stringify(edge))).toEqual(edge)
    expect(EDGE_KINDS).toContain(edge.kind)
  })

  it('adds the new fields to existing types as optional', () => {
    expectTypeOf<undefined>().toExtend<T.ContentBlock['subagent_ref']>()
    expectTypeOf<undefined>().toExtend<T.Message['task_notification']>()
    expectTypeOf<undefined>().toExtend<T.Message['message_id']>()
    expectTypeOf<undefined>().toExtend<T.ConversationListItem['subagent_count']>()
    expectTypeOf<undefined>().toExtend<T.ConversationListItem['internal_run_count']>()
    expectTypeOf<undefined>().toExtend<T.ConversationSummary['subagent_count']>()
    expectTypeOf<undefined>().toExtend<T.ConversationSummary['internal_run_count']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['is_internal']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['internal_kind']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['transcript_state']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['invocations']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['fork_of']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['forks']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['continued_from']>()
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['continued_in']>()
  })

  it('a payload from before #46 still fits (every new field optional)', () => {
    const block = { type: 'text', text: 'hi' } satisfies T.ContentBlock
    const message = {
      uuid: 'm1',
      sender: 'human',
      text: 'hi',
      content: [block],
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      truncated: false,
      parent_message_uuid: null,
      attachments: [],
      files: [],
    } satisfies T.Message
    const detail = {
      uuid: SESSION,
      name: 'n',
      summary: '',
      model: '',
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      is_starred: false,
      message_count: 1,
      human_message_count: 1,
      has_branches: false,
      source: 'CLAUDE_CODE',
      messages: [message],
      current_leaf_message_uuid: 'm1',
    } satisfies T.ConversationDetail
    expect(JSON.parse(JSON.stringify(detail))).toEqual(detail)
  })
})
