/** The list scope of the Subagents tab (issue #46). Skeleton from P1-14; P1-21 builds it. */
import type { ReactNode } from 'react'
import type { ConversationListItem } from '@/lib/types'

export interface ListActivityViewProps {
  /** The Conversation List's visible sessions, with no exception for the center. */
  conversations: ConversationListItem[]
  center: string | null
  onOpenSession: (uuid: string) => void
}

export const ListActivityView: (props: ListActivityViewProps) => ReactNode = () => null
