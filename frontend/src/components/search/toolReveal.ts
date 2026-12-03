import type { ContentBlock, Message } from '@/lib/types'

import { computeHighlightRanges } from './highlightRanges'

/**
 * Which tool blocks of the active search hit's message to expand
 * (2026-10-21). Since issue #84 the search skips tool content while Show
 * Tools is off, so the caller uses this only with Show Tools on: the tool
 * blocks that hold the match open, expanded and highlighted.
 *
 * Rules:
 *   - A tool block matches when its visible text holds a query term:
 *     the tool name and the input JSON for a call, the text for a result.
 *     The matching is the same as for the in-bubble `<mark>` highlights.
 *   - When the message's visible text holds the match, reveal nothing.
 *   - When nothing matches (the server's full-text search stems words, so
 *     "running" can match "run"), reveal every tool block, so that the
 *     bubble is not empty.
 */
export function revealedToolBlockIndexes(message: Message, query: string): number[] {
  if (!query.trim()) return []
  const blocks = message.content ?? []
  const toolIndexes: number[] = []
  const matching: number[] = []
  blocks.forEach((block, index) => {
    if (block.type !== 'tool_use' && block.type !== 'tool_result') return
    toolIndexes.push(index)
    if (hasMatch(toolBlockText(block), query)) matching.push(index)
  })
  if (matching.length > 0) return matching
  if (toolIndexes.length === 0) return []
  const visibleText = [
    message.text ?? '',
    ...blocks.filter((b) => b.type === 'text').map((b) => b.text ?? ''),
  ].join('\n')
  return hasMatch(visibleText, query) ? [] : toolIndexes
}

/**
 * Issue #46: the index of the call `toolUseId` in the message, or -1. A link
 * to a call (`?tool=<id>`, the `#tool-<id>` anchor) reveals it, also with
 * Show Tools off.
 */
export function toolUseBlockIndex(message: Message, toolUseId: string | null): number {
  if (!toolUseId) return -1
  return (message.content ?? []).findIndex((b) => b.type === 'tool_use' && b.id === toolUseId)
}

/** The text that a tool block shows when it is expanded. */
export function toolBlockText(block: ContentBlock): string {
  if (block.type === 'tool_use') {
    return `${block.name ?? ''}\n${JSON.stringify(block.input ?? null, null, 2)}`
  }
  if (block.type === 'tool_result') {
    return (block.content ?? [])
      .filter((b) => b.type === 'text')
      .map((b) => b.text ?? '')
      .join('\n')
  }
  return ''
}

function hasMatch(text: string, query: string): boolean {
  return text.length > 0 && computeHighlightRanges(text, query, -1, -1).length > 0
}
