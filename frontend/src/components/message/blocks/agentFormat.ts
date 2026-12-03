/**
 * Words and numbers of the agent block and the "Subagent finished" card
 * (issue #46, PLANS/contracts/46-phase1/ui-words.md §3). An unknown counter
 * is "—", never 0.
 */
import type { InternalKind, InvocationUsage } from '@/lib/types'

export const UNKNOWN = '—'

const OUTCOME_WORDS: Record<string, string> = {
  launched: 'launched; completion not observed',
}

/** The outcome's words; a new raw status shows as itself. Never "running". */
export function outcomeWords(outcome: string | null | undefined): string {
  if (!outcome) return 'unknown'
  return OUTCOME_WORDS[outcome] ?? outcome
}

/** The chip color. A raw status or `unknown` stays neutral, never a success color. */
export function outcomeClass(outcome: string | null | undefined): string {
  switch (outcome) {
    case 'completed':
      return 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200'
    case 'failed':
    case 'killed':
      return 'bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200'
    case 'interrupted':
      return 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200'
    case 'launched':
      return 'bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200'
    default:
      return 'agent-outcome-neutral bg-zinc-200 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200'
  }
}

/** The name of an internal run (ui-words.md §2), also the agent route's title. */
export const INTERNAL_WORDS: Record<InternalKind, string> = {
  compact: 'Compaction',
  aside_question: 'Side question',
}

/** 99600 → "99.6k", 1000 → "1k", 1200000 → "1.2M". */
export function formatTokens(n: number | null | undefined): string {
  if (n == null) return UNKNOWN
  const short = (v: number, unit: string) => `${v.toFixed(1).replace(/\.0$/, '')}${unit}`
  if (n < 1000) return String(n)
  if (n < 999_950) return short(n / 1000, 'k')
  return short(n / 1_000_000, 'M')
}

/** 228000 → "3m 48s", 1497 → "1s", 3_720_000 → "1h 2m". */
export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return UNKNOWN
  const s = Math.round(ms / 1000)
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

/** ["36 tools", "3m 48s", "99.6k tokens"]; each unknown counter is "—". */
export function usageParts(usage: InvocationUsage | null | undefined): string[] {
  const tools = usage?.tool_uses
  return [
    tools == null ? `${UNKNOWN} tools` : `${tools} ${tools === 1 ? 'tool' : 'tools'}`,
    formatDuration(usage?.duration_ms),
    `${formatTokens(usage?.total_tokens)} tokens`,
  ]
}
