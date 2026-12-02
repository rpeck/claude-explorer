import { useState } from 'react'
import { Link } from 'react-router'
import { ChevronRight } from 'lucide-react'
import type { NoticeKind, TaskNotification } from '@/lib/types'
import { cn } from '@/lib/utils'
import { NOTICE_LABELS } from '@/lib/modelName'
import { outcomeClass, outcomeWords, usageParts } from './blocks/agentFormat'

interface NoticeRowProps {
  kind: NoticeKind
  text: string
  /** Issue #46: a known agent's task notification; the row becomes the "Subagent finished" card. */
  taskNotification?: TaskNotification
  /** The session that holds the row; "Open agent" links from it. */
  sessionUuid?: string
}

/** A notice that Claude Code wrote into the session: muted and folded (issue #52, part B). */
export function NoticeRow({ kind, text, taskNotification, sessionUuid }: NoticeRowProps) {
  const [open, setOpen] = useState(false)
  if (taskNotification) return <SubagentFinishedCard note={taskNotification} text={text} sessionUuid={sessionUuid} />
  return (
    <div data-testid="notice-row" data-kind={kind} className="flex flex-col gap-1 text-xs text-zinc-500 dark:text-zinc-400">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1 self-start italic hover:text-zinc-700 dark:hover:text-zinc-200"
      >
        <ChevronRight className={cn('h-3 w-3 transition-transform', open && 'rotate-90')} />
        {NOTICE_LABELS[kind]}
      </button>
      {open && <pre className="whitespace-pre-wrap pl-4 font-mono">{text}</pre>}
    </div>
  )
}

interface SubagentFinishedCardProps {
  note: TaskNotification
  text: string
  sessionUuid?: string
}

/** Status, summary, usage, "Open agent"; "Raw" shows the row's text. The backend set `task_id` only for a known agent. */
function SubagentFinishedCard({ note, text, sessionUuid }: SubagentFinishedCardProps) {
  const [raw, setRaw] = useState(false)
  return (
    <div
      data-testid="subagent-finished-card"
      className="flex flex-col gap-1 rounded-md border border-violet-200 bg-violet-50 px-3 py-2 text-xs text-zinc-700 dark:border-violet-800 dark:bg-violet-950 dark:text-zinc-300"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-violet-900 dark:text-violet-100">Subagent finished</span>
        <span data-testid="agent-outcome" className={cn('rounded px-1.5 py-0.5', outcomeClass(note.status))}>
          {outcomeWords(note.status)}
        </span>
        <span>{usageParts(note.usage).join(' · ')}</span>
        {sessionUuid && (
          <Link
            to={`/conversations/${encodeURIComponent(sessionUuid)}/agents/${encodeURIComponent(note.task_id)}`}
            className="text-blue-600 hover:underline dark:text-blue-400"
          >
            Open agent
          </Link>
        )}
        <button
          type="button"
          aria-expanded={raw}
          onClick={() => setRaw((v) => !v)}
          className="text-zinc-500 hover:underline dark:text-zinc-400"
        >
          Raw
        </button>
      </div>
      {note.summary && <div>{note.summary}</div>}
      {raw && <pre className="whitespace-pre-wrap font-mono">{text}</pre>}
    </div>
  )
}
