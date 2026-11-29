/**
 * Issue #93: fill the optional "start a session" command template. Explorer
 * copies the result and never runs it (plan §2.5.2).
 *
 * - {repo} and {issue} are checked (owner/repo, digits); an invalid value
 *   becomes "".
 * - R130 S1: {title} and {cwd} must be inert in bash, zsh, cmd.exe, and
 *   PowerShell. Explorer cannot know which shell the user pastes into, and
 *   quoting alone is not enough: cmd.exe does not treat ' as a quote, and
 *   PowerShell ends a command at ";". So each value keeps only the safe
 *   characters (UNSAFE_TITLE_RE, SAFE_CWD_RE) and fills inside one pair of '.
 *   - {title}: each other character (a newline too) becomes a space; runs of
 *     spaces become one, and the ends are trimmed. A title that starts with
 *     "-" gets a leading space, so no program reads it as a flag.
 *   - {cwd}: an absolute path of only safe characters fills unchanged; any
 *     other value fills as ''. A changed path would name another folder.
 *   - No ' can remain, so no escape is needed.
 * - Inside double quotes, interactive bash and zsh still run history
 *   expansion, so the template must put {title} and {cwd} outside quotes
 *   (placeholdersInQuotes).
 */
export interface StartCommandValues {
  repo: string | null
  issue: number | string
  title: string
  cwd: string
}

export const REPO_RE = /^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9._-]+$/
const ABSOLUTE_RE = /^(?:\/|[A-Za-z]:[\\/])/
/** Unicode letters and digits, space, and - _ . , : / # @ + = (R130 S1). */
const UNSAFE_TITLE_RE = /[^\p{L}\p{N} \-_.,:/#@+=]/gu
/** The {title} set plus \ and ~, for a path. */
const SAFE_CWD_RE = /^[\p{L}\p{N} \-_.,:/#@+=\\~]*$/u

/** The {title} word: unsafe characters become spaces, then one pair of '. */
export function safeTitle(value: string): string {
  const kept = value.normalize('NFC').replace(UNSAFE_TITLE_RE, ' ').replace(/ {2,}/g, ' ').trim()
  return "'" + (kept.startsWith('-') ? ' ' + kept : kept) + "'"
}

/** The {cwd} word: an absolute path of safe characters, unchanged, else ''. */
export function safeCwd(value: string): string {
  return ABSOLUTE_RE.test(value) && SAFE_CWD_RE.test(value) ? "'" + value + "'" : "''"
}

/**
 * True when {title} or {cwd} stands inside a '...' or "..." of the template.
 * The scan follows POSIX rules: a backslash escapes the next character
 * outside single quotes, and nothing is special inside single quotes.
 */
export function placeholdersInQuotes(template: string): boolean {
  let quote: "'" | '"' | null = null
  for (let i = 0; i < template.length; i++) {
    const c = template[i]
    if (quote !== "'" && c === '\\') {
      i++
      continue
    }
    if (quote === null && (c === "'" || c === '"')) quote = c
    else if (quote !== null && c === quote) quote = null
    else if (quote !== null && (template.startsWith('{title}', i) || template.startsWith('{cwd}', i))) return true
  }
  return false
}

export function fillStartCommand(template: string, values: StartCommandValues): string {
  const issue = String(values.issue)
  const title = values.title ?? ''
  const cwd = values.cwd ?? ''
  const filled: Record<string, string> = {
    repo: values.repo && REPO_RE.test(values.repo) ? values.repo : '',
    issue: /^\d+$/.test(issue) ? issue : '',
    title: safeTitle(title),
    cwd: safeCwd(cwd),
  }
  // One pass, so a value that holds "{issue}" is not filled again.
  return template.replace(/\{(repo|issue|title|cwd)\}/g, (_m, name: string) => filled[name])
}
