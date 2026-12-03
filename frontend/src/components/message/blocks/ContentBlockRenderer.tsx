import type { ContentBlock } from '@/lib/types'
import type { CcImageEntries } from './imageCollection'
import { ToolUseBlock, ToolResultBlock } from './ToolBlocks'
import { CcImageMarkerText, InlineImageBlock } from './ImageBlocks'
import { CodeRunBlock } from './CodeRunBlock'
import { AgentToolBlock } from './AgentToolBlock'
import type { RemoteImageMode } from '../remoteImages'

interface ContentBlockListProps {
  content: ContentBlock[]
  showToolCalls: boolean
  /** Issue #90: Show Code Mode. A `code_run` block renders only when true. */
  showCodeMode?: boolean
  expandAll?: boolean
  /** Indexes of the tool blocks that hold the active search hit
   *  (2026-10-21). They render, expanded, even when tool calls are
   *  hidden. */
  revealedToolBlocks?: readonly number[]
  /** Issue #46: the call that a link opened (`?tool=`); it gets the highlight. */
  revealToolUseId?: string | null
  ccImageEntries: CcImageEntries
  onOpenCcImage: (index: number) => void
  searchQuery?: string
  /** D1: the remote-image rule of this conversation view (remoteImages.ts). */
  remoteImages?: RemoteImageMode
  /** Issue #46: the session that holds the message; agent blocks link from it. */
  sessionUuid?: string
}

/**
 * Renders an ordered list of message content blocks. Thin pass-through:
 * threads each block + its block index into `ContentBlockRenderer`,
 * which is the discriminated switch over the block type.
 */
export function ContentBlockList({
  content,
  showToolCalls,
  showCodeMode = false,
  expandAll,
  revealedToolBlocks,
  revealToolUseId = null,
  ccImageEntries,
  onOpenCcImage,
  searchQuery,
  remoteImages = 'load',
  sessionUuid = '',
}: ContentBlockListProps) {
  return (
    <>
      {content.map((block, index) => (
        <ContentBlockRenderer
          key={index}
          block={block}
          blockIndex={index}
          showToolCalls={showToolCalls}
          showCodeMode={showCodeMode}
          expandAll={expandAll}
          revealed={revealedToolBlocks?.includes(index) ?? false}
          revealTarget={revealToolUseId != null && block.id === revealToolUseId}
          ccImageEntries={ccImageEntries}
          onOpenCcImage={onOpenCcImage}
          searchQuery={searchQuery}
          remoteImages={remoteImages}
          sessionUuid={sessionUuid}
        />
      ))}
    </>
  )
}

interface ContentBlockRendererProps {
  block: ContentBlock
  blockIndex: number
  showToolCalls: boolean
  showCodeMode?: boolean
  expandAll?: boolean
  /** This tool block holds the active search hit: render it, expanded. */
  revealed?: boolean
  /** Issue #46: this call is the one a link opened: highlight it. */
  revealTarget?: boolean
  ccImageEntries: CcImageEntries
  onOpenCcImage: (index: number) => void
  searchQuery?: string
  /** D1: the remote-image rule of this conversation view (remoteImages.ts). */
  remoteImages?: RemoteImageMode
  /** Issue #46: the session that holds the message; agent blocks link from it. */
  sessionUuid?: string
}

/**
 * Discriminated switch over `ContentBlock.type`.
 *
 * Note `ContentBlock.type` is closed on the TS side (`'text' |
 * 'tool_use' | 'tool_result' | 'image' | 'thinking'`) while open on the
 * backend side (`str`) — see lib/types.ts:120-129. The `default` arm
 * therefore must `return null` for forward-compat with new Anthropic
 * block types.
 */
export function ContentBlockRenderer({
  block,
  blockIndex,
  showToolCalls,
  showCodeMode = false,
  expandAll,
  revealed = false,
  revealTarget = false,
  ccImageEntries,
  onOpenCcImage,
  searchQuery,
  remoteImages = 'load',
  sessionUuid = '',
}: ContentBlockRendererProps) {
  switch (block.type) {
    case 'text':
      return (
        <CcImageMarkerText
          content={block.text || ''}
          showToolCalls={showToolCalls}
          startCcIndex={ccImageEntries.blockOffsets[blockIndex] ?? 0}
          onOpenCcImage={onOpenCcImage}
          searchQuery={searchQuery}
          remoteImages={remoteImages}
        />
      )
    case 'tool_use': {
      if (!(showToolCalls || revealed)) return null
      // Issue #46: an Agent, Task, Workflow, SendMessage, or spawn_agent call with a ref.
      const call = block.subagent_ref ? (
        <AgentToolBlock
          block={block}
          sessionUuid={sessionUuid}
          forceExpanded={expandAll || revealed}
          searchQuery={searchQuery}
        />
      ) : (
        <ToolUseBlock
          name={block.name || ''}
          input={block.input}
          forceExpanded={expandAll || revealed}
          searchQuery={searchQuery}
          fromCodeMode={block.from_code_mode === true}
          ambiguousWith={block.ambiguous_with}
          peerRef={block.peer_ref}
        />
      )
      if (!block.id) return call
      // Issue #46: the `#tool-<id>` anchor; links open a call with `?tool=<id>`.
      return (
        <div
          id={`tool-${block.id}`}
          data-tool-use-id={block.id}
          {...(revealTarget ? { 'data-tool-reveal': '' } : {})}
          className={revealTarget ? 'rounded-md ring-2 ring-yellow-400' : undefined}
        >
          {call}
        </div>
      )
    }
    case 'code_run':
      return showCodeMode ? <CodeRunBlock block={block} searchQuery={searchQuery} remoteImages={remoteImages} /> : null
    case 'tool_result':
      return showToolCalls || revealed ? (
        <ToolResultBlock
          content={block.content || []}
          forceExpanded={expandAll || revealed}
          searchQuery={searchQuery}
        />
      ) : null
    case 'image': {
      // Claude Code embeds images as inline content blocks of shape
      // { type: 'image', source: { type: 'base64', media_type: '...', data: '...' } }
      // alongside a sibling text block carrying the "[Image #N]"
      // marker. Click opens the in-page lightbox (Issue #1).
      const ccIndex = ccImageEntries.blockOffsets[blockIndex] ?? 0
      return (
        <InlineImageBlock
          source={block.source}
          onOpen={() => onOpenCcImage(ccIndex)}
          remoteImages={remoteImages}
        />
      )
    }
    default:
      return null
  }
}
