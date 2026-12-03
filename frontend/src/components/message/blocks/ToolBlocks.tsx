import { useState } from 'react'
import { ChevronDown, ChevronRight, Copy, Check } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useCopyFeedback } from '@/hooks/useCopyFeedback'
import { errorToast } from '@/lib/errorToast'
import type { ContentBlock, PeerRef } from '@/lib/types'
import { PeerLink } from '@/components/message/PeerMessageRow'
import { HighlightedText } from '@/components/HighlightedText'

interface ToolUseBlockProps {
  name: string
  input: unknown
  forceExpanded?: boolean
  /** The active search query: its matches get `<mark>` highlights. */
  searchQuery?: string
  /** Issue #90: a Code Mode script made this call, but no exact link names which one. */
  fromCodeMode?: boolean
  /** The runs that were open when it ran (Codex, two or more alive cells). */
  ambiguousWith?: string[]
  /** Issue #91: the other side of a message between sessions. */
  peerRef?: PeerRef
}

export function ToolUseBlock({
  name,
  input,
  forceExpanded,
  searchQuery = '',
  fromCodeMode = false,
  ambiguousWith,
  peerRef,
}: ToolUseBlockProps) {
  const [isExpanded, setIsExpanded] = useState(false)
  const { copied, trigger } = useCopyFeedback()

  const expanded = forceExpanded || isExpanded
  const inputJson = JSON.stringify(input, null, 2)

  const handleCopy = async () => {
    // LOW-1 (council follow-up): see MessageBubble.handleCopyMessage for
    // rationale. Flip the success affordance only on a resolved promise.
    try {
      await navigator.clipboard.writeText(inputJson)
      trigger()
    } catch {
      errorToast('Failed to copy to clipboard.')
    }
  }

  return (
    <div className="my-2 rounded-md border border-amber-200 bg-amber-50 dark:border-amber-800 dark:bg-amber-950">
      <button
        type="button"
        onClick={() => setIsExpanded(!isExpanded)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm font-medium text-amber-800 dark:text-amber-200"
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4" />
        ) : (
          <ChevronRight className="h-4 w-4" />
        )}
        <span>
          Tool: <HighlightedText text={name} query={searchQuery} />
        </span>
        {fromCodeMode && (
          <span className="text-xs font-normal text-amber-700 dark:text-amber-300" data-testid="tool-from-code-mode">
            {ambiguousWith && ambiguousWith.length > 1
              ? `made by a Code Mode script (one of ${ambiguousWith.length} running)`
              : 'made by a Code Mode script'}
          </span>
        )}
      </button>
      {peerRef && (
        <div className="px-3 pb-2 text-xs text-zinc-500 dark:text-zinc-400">
          <PeerLink peer={peerRef} prefix={peerRef.kind === 'sent' ? 'Sent to' : 'From'} />
        </div>
      )}
      {expanded && (
        <div className="relative border-t border-amber-200 dark:border-amber-800">
          <Button
            variant="ghost"
            size="icon"
            className="absolute right-2 top-2 h-6 w-6"
            onClick={handleCopy}
          >
            {copied ? (
              <Check className="h-3 w-3 text-green-500" />
            ) : (
              <Copy className="h-3 w-3" />
            )}
          </Button>
          <pre className="overflow-x-auto p-3 text-xs text-amber-900 dark:text-amber-100">
            <HighlightedText text={inputJson} query={searchQuery} />
          </pre>
        </div>
      )}
    </div>
  )
}

interface ToolResultBlockProps {
  content: ContentBlock[]
  forceExpanded?: boolean
  /** The active search query: its matches get `<mark>` highlights. */
  searchQuery?: string
}

export function ToolResultBlock({ content, forceExpanded, searchQuery = '' }: ToolResultBlockProps) {
  const [isExpanded, setIsExpanded] = useState(false)

  const expanded = forceExpanded || isExpanded

  // Extract text content for preview
  const textContent = content
    .filter((b) => b.type === 'text')
    .map((b) => b.text)
    .join('\n')

  const previewLength = 200
  const needsTruncation = textContent.length > previewLength
  // Issue #46: an async Agent call's launch result is one line; the toggle shows the full text.
  const launchLine = textContent.startsWith('Async agent launched')

  return (
    <div className="my-2 rounded-md border border-zinc-200 bg-zinc-50 dark:border-zinc-700 dark:bg-zinc-900">
      <button
        type="button"
        onClick={() => setIsExpanded(!isExpanded)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm font-medium text-zinc-700 dark:text-zinc-300"
      >
        {expanded ? (
          <ChevronDown className="h-4 w-4" />
        ) : (
          <ChevronRight className="h-4 w-4" />
        )}
        <span>{launchLine ? 'Async agent launched' : 'Tool Result'}</span>
        {!expanded && needsTruncation && !launchLine && (
          <span className="text-xs text-zinc-500">
            ({textContent.length} chars)
          </span>
        )}
      </button>
      {expanded && (
        <div className="border-t border-zinc-200 p-3 dark:border-zinc-700">
          <pre className="overflow-x-auto whitespace-pre-wrap text-xs text-zinc-700 dark:text-zinc-300">
            <HighlightedText text={textContent} query={searchQuery} />
          </pre>
        </div>
      )}
    </div>
  )
}
