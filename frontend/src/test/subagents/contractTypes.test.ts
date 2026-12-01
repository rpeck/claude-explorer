/**
 * Issue #46 Phase 1, P1-01 delivery 1: the frontend contract types.
 *
 * The same fixed names as backend/tests/test_46_contract_models.py: the new
 * types, the node kinds, the edge kinds, and the new optional fields.
 *
 * The checks are compile-time (`tsc -b` in scripts/check.py). Each check that
 * fails before the coder's change carries `@ts-expect-error 46 P1-01`, the
 * compile-time strict xfail: once the type or field exists, the directive is
 * unused, tsc fails, and the coder removes it. The namespace import makes
 * each missing name fail on its own line only.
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
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.SubagentGraph>().toBeObject()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.SubagentNode>().toBeObject()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.WorkflowNode>().toBeObject()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.SubagentEdge>().toBeObject()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.Invocation>().toBeObject()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.Step>().toBeObject()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.StepsPage>().toBeObject()
  })

  it('node kinds and edge kinds are exactly the brief sets', () => {
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.SubagentNode['kind']>().toEqualTypeOf<NodeKind>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<T.SubagentEdge['kind']>().toEqualTypeOf<EdgeKind>()
    expect(new Set(NODE_KINDS).size).toBe(6)
    expect(new Set(EDGE_KINDS).size).toBe(5)
  })

  it('a node has a source and a locator; a Codex or fork node has agent_id null', () => {
    // @ts-expect-error 46 P1-01
    expectTypeOf<'CLAUDE_CODE' | 'CODEX'>().toExtend<T.SubagentNode['source']>()
    const agentLocator = { session_uuid: SESSION, agent_id: AGENT }
    const conversationLocator = { session_uuid: SESSION, agent_id: null }
    // @ts-expect-error 46 P1-01
    expectTypeOf(agentLocator).toExtend<T.SubagentNode['locator']>()
    // @ts-expect-error 46 P1-01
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
      // @ts-expect-error 46 P1-01
    } satisfies T.SubagentEdge
    expect(JSON.parse(JSON.stringify(edge))).toEqual(edge)
    expect(EDGE_KINDS).toContain(edge.kind)
  })

  it('adds the new fields to existing types as optional', () => {
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ContentBlock['subagent_ref']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.Message['task_notification']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.Message['message_id']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationListItem['subagent_count']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationListItem['internal_run_count']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationSummary['subagent_count']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationSummary['internal_run_count']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['is_internal']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['internal_kind']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['transcript_state']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['invocations']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['fork_of']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['forks']>()
    // @ts-expect-error 46 P1-01
    expectTypeOf<undefined>().toExtend<T.ConversationDetail['continued_from']>()
    // @ts-expect-error 46 P1-01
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
