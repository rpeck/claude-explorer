import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { Sun, Moon, Monitor, Settings, Keyboard, Database, Info, ExternalLink, FileText, FolderTree, Play, ImageOff, Search } from 'lucide-react'
import { isProjectKey } from '@/lib/conversationListView'
import { placeholdersInQuotes } from '@/components/tickets/startCommand'
import {
  useSettings,
  isTheme,
  isKeyboardMode,
  isMarkdownExportMode,
} from '@/contexts/SettingsContext'
import { RadioGroup } from '@/components/ui/radio-group'
import { RadioOptionCard } from '@/components/ui/RadioOptionCard'
import { CheckboxRow } from '@/components/ui/CheckboxRow'
import { useConfig, useConfigStats } from '@/hooks/useConversations'

export function SettingsPage() {
  const {
    theme,
    setTheme,
    keyboardMode,
    setKeyboardMode,
    markdownExportMode,
    setMarkdownExportMode,
    listProjectKey,
    setListProjectKey,
    startSessionCommand,
    setStartSessionCommand,
    loadRemoteImagesFromOtherMachines,
    setLoadRemoteImagesFromOtherMachines,
    includeInternalRuns,
    setIncludeInternalRuns,
  } = useSettings()
  // The typed value until blur; null shows the saved value.
  const [startDraft, setStartDraft] = useState<string | null>(null)
  // V1 polish 2026-05-24 (Bug 2) — the previous
  // `export.includeCompactContent` pref + checkbox was REMOVED. The
  // conversation header's "Show Compactions" checkbox now drives BOTH
  // viewer visibility AND export inclusion (single source of truth).
  const navigate = useNavigate()

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === 'Escape') {
        e.preventDefault()
        navigate(-1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [navigate])
  // /config is fast (no directory walk) and used everywhere; the slow
  // /config/stats variant populates conversation_count and is fetched
  // only here on the Settings page where the user is willing to wait.
  //
  // 2026-05-23 (perf — React Query duplicate-fetch fix): switched from
  // inline `useQuery({ queryKey: ['config'] })` to the shared
  // `useConfig()` / `useConfigStats()` hooks. The inline-vs-hook split
  // meant SettingsPage AND ConfigCorruptionBanner each subscribed to
  // ['config'] separately. React Query's queryKey-based dedup happens
  // to handle this correctly (identical key shape → shared observer),
  // but the inline form was brittle to any future rename of
  // queryKeys.config. Single source of truth via the hook eliminates
  // the foot-gun.
  //
  // Hunt #5 (2026-05-18): dropped `staleTime: Infinity` to inherit the
  // queryClient default (30s). The previous inline `Infinity` used to
  // OVERRIDE the useConfigStats hook's TTL per-observer; the hook form
  // now ensures lockstep.
  const { data: config } = useConfig()
  const { data: stats } = useConfigStats()

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-2xl p-6">
        <header className="mb-8">
          <h1 className="flex items-center gap-2 text-2xl font-semibold text-zinc-900 dark:text-zinc-100">
            <Settings className="h-6 w-6" />
            Settings
          </h1>
          <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
            Customize your Claude Explorer experience
          </p>
        </header>

        <div className="space-y-8">
          {/* Theme Section */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <Sun className="h-5 w-5" />
              Appearance
            </h2>
            <div className="space-y-3">
              {/* Phase 1 a11y: group-header for the RadioGroup. <label>
                  without an associated control isn't valid; use a <div>
                  and wire it to RadioGroup via aria-labelledby so SR
                  users hear "Theme" as the group name. */}
              <div
                id="settings-theme-label"
                className="text-sm font-medium text-zinc-700 dark:text-zinc-300"
              >
                Theme
              </div>
              <RadioGroup
                value={theme}
                onValueChange={(value) => {
                  // Radix hands us a `string`; only accept values in the
                  // Theme union. Unknown values (corrupted persisted
                  // state, future Radix change) are silently rejected.
                  if (isTheme(value)) setTheme(value)
                }}
                className="grid grid-cols-3 gap-3"
                aria-labelledby="settings-theme-label"
              >
                {/* P1.3 (2026-05-30): the prior inline <label>+<RadioGroupItem>
                    triplets — each with its own oxlint-disable rationale
                    block — now live behind <RadioOptionCard>. See the
                    component for the Phase 1 a11y rationale. */}
                <RadioOptionCard
                  value="light"
                  title="Light"
                  icon={<Sun className="h-4 w-4" />}
                  active={theme === 'light'}
                  layout="inline"
                />
                <RadioOptionCard
                  value="dark"
                  title="Dark"
                  icon={<Moon className="h-4 w-4" />}
                  active={theme === 'dark'}
                  layout="inline"
                />
                <RadioOptionCard
                  value="system"
                  title="System"
                  icon={<Monitor className="h-4 w-4" />}
                  active={theme === 'system'}
                  layout="inline"
                />
              </RadioGroup>
            </div>
          </section>

          {/* Keyboard Navigation Section */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <Keyboard className="h-5 w-5" />
              Keyboard Navigation
            </h2>
            <div className="space-y-3">
              {/* Phase 1 a11y: group-header for the RadioGroup. See
                  Theme section above for rationale. */}
              <div
                id="settings-keyboard-mode-label"
                className="text-sm font-medium text-zinc-700 dark:text-zinc-300"
              >
                Keyboard Mode
              </div>
              <RadioGroup
                value={keyboardMode}
                onValueChange={(value) => {
                  if (isKeyboardMode(value)) setKeyboardMode(value)
                }}
                className="grid grid-cols-2 gap-3"
                aria-labelledby="settings-keyboard-mode-label"
              >
                <RadioOptionCard
                  value="emacs"
                  title="Emacs"
                  description="Ctrl+N/P, Ctrl+F/B, Ctrl+S"
                  active={keyboardMode === 'emacs'}
                  layout="stacked"
                />
                <RadioOptionCard
                  value="vim"
                  title="Vim"
                  description="j/k, l/h, /, gg/G"
                  active={keyboardMode === 'vim'}
                  layout="stacked"
                />
              </RadioGroup>
              <p className="text-xs text-zinc-500 dark:text-zinc-400">
                Press <kbd className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-xs dark:bg-zinc-800">?</kbd> anywhere to see all keyboard shortcuts
              </p>
            </div>
          </section>

          {/* Conversation List: what a "project" is in the list's project
              picker and its folders (PLANS/2026.10.26-list-project-key.md). */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800" data-section="conversation-list">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <FolderTree className="h-5 w-5" />
              Conversation List
            </h2>
            <div className="space-y-3">
              <div
                id="settings-project-key-label"
                className="text-sm font-medium text-zinc-700 dark:text-zinc-300"
              >
                Projects are
              </div>
              <RadioGroup
                value={listProjectKey}
                onValueChange={(value) => {
                  if (isProjectKey(value)) setListProjectKey(value)
                }}
                className="grid grid-cols-2 gap-3"
                aria-labelledby="settings-project-key-label"
              >
                <RadioOptionCard
                  value="path"
                  id="settings-project-key-path-radio"
                  title="Folder path"
                  description="Each folder is its own project."
                  active={listProjectKey === 'path'}
                  layout="stacked"
                  testId="settings-project-key-path"
                />
                <RadioOptionCard
                  value="name"
                  id="settings-project-key-name-radio"
                  title="Folder name"
                  description="Folders with the same name are one project."
                  active={listProjectKey === 'name'}
                  layout="stacked"
                  testId="settings-project-key-name"
                />
              </RadioGroup>
            </div>
          </section>

          {/* Issue #46 (UX.md §10): the one internal-runs toggle, default off.
              Words: PLANS/contracts/46-phase1/ui-words.md §5. */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800" data-section="internal-runs">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <Search className="h-5 w-5" />
              Search
            </h2>
            <CheckboxRow
              label="Include internal runs in search and MCP"
              checked={includeInternalRuns}
              onCheckedChange={setIncludeInternalRuns}
            />
            <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
              Internal runs are runs that the agent starts by itself: Claude Code compactions and side questions, and
              Codex compactions. They always show in the Activity page&apos;s &quot;Internal runs&quot; group. Turn this on
              to search them and to let MCP clients list and read them, for example to have Claude Code study how old
              sessions were compacted.
            </p>
          </section>

          {/* D1: remote images in sessions from other machines (UX.md →
              "Machines" → "Remote images"). Default off. */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800" data-section="remote-images">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <ImageOff className="h-5 w-5" />
              Remote Images
            </h2>
            <CheckboxRow
              label="Load remote images in sessions from other machines"
              checked={loadRemoteImagesFromOtherMachines}
              onCheckedChange={setLoadRemoteImagesFromOtherMachines}
            />
            <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
              A remote image tells its server that someone opened the session. Sessions from this machine always load
              their images.
            </p>
          </section>

          {/* Export Section (Markdown + PDF) */}
          {/* Unified 2026-05-29: a single tri-state radio binds to
              `markdownExportMode`, the canonical key the conversation
              header's Markdown dialog also reads/writes. Previously a
              boolean checkbox + 2-radio dialect group wrote to orphan
              keys (`markdownBundleImages` + `markdownDialect`) that the
              dialog and exporter ignored — so the user's Settings choice
              never reached the export. */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800" data-section="markdown-export">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <FileText className="h-5 w-5" />
              Export
            </h2>
            <div className="space-y-3">
              <div
                id="settings-markdown-export-mode-label"
                className="text-sm font-medium text-zinc-700 dark:text-zinc-300"
              >
                Default Markdown export mode
              </div>
              <p className="mt-0.5 mb-2 text-xs text-zinc-500 dark:text-zinc-400">
                Sets the default radio in the Markdown export dialog. Inline produces a single <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-[11px] dark:bg-zinc-800">.md</code> file. Bundle CommonMark and Bundle Obsidian produce a zip with <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-[11px] dark:bg-zinc-800">conversation.md</code> + <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-[11px] dark:bg-zinc-800">images/</code> + <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-[11px] dark:bg-zinc-800">attachments/</code>; Obsidian uses wikilink syntax for inline previews in Obsidian.
              </p>
              <RadioGroup
                value={markdownExportMode}
                onValueChange={(value) => {
                  if (isMarkdownExportMode(value)) setMarkdownExportMode(value)
                }}
                className="space-y-2"
                aria-labelledby="settings-markdown-export-mode-label"
              >
                <RadioOptionCard
                  value="inline"
                  id="settings-md-mode-inline"
                  title="Inline"
                  description="Single .md file. Images embedded inline or omitted."
                  active={markdownExportMode === 'inline'}
                  layout="stacked"
                />
                <RadioOptionCard
                  value="bundle-commonmark"
                  id="settings-md-mode-bundle-cm"
                  title="Bundle CommonMark"
                  description={
                    <>
                      Zip with conversation.md, images/, attachments/. Standard Markdown links (
                      <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-[11px] dark:bg-zinc-800">
                        ![alt](images/x.png)
                      </code>
                      ).
                    </>
                  }
                  active={markdownExportMode === 'bundle-commonmark'}
                  layout="stacked"
                />
                <RadioOptionCard
                  value="bundle-obsidian"
                  id="settings-md-mode-bundle-ob"
                  title="Bundle Obsidian"
                  description={
                    <>
                      Same as CommonMark but uses Obsidian wikilinks (
                      <code className="rounded bg-zinc-100 px-1 py-0.5 font-mono text-[11px] dark:bg-zinc-800">
                        ![[images/x.png]]
                      </code>
                      ).
                    </>
                  }
                  active={markdownExportMode === 'bundle-obsidian'}
                  layout="stacked"
                />
              </RadioGroup>
            </div>
          </section>

          {/* Issue #93: the optional "start a session" template. Explorer fills
              it and copies it on a ticket page; it never runs it. */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800" data-section="start-session">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <Play className="h-5 w-5" />
              Start a Session
            </h2>
            <label
              htmlFor="start-session-command-input"
              className="block text-sm font-medium text-zinc-700 dark:text-zinc-300"
            >
              Start session command
            </label>
            <input
              id="start-session-command-input"
              data-testid="start-session-command-input"
              type="text"
              value={startDraft ?? startSessionCommand}
              onChange={(e) => setStartDraft(e.target.value)}
              // Save on blur, not on each key: each save is one preferences write.
              onBlur={(e) => {
                if (e.target.value !== startSessionCommand) setStartSessionCommand(e.target.value)
                setStartDraft(null)
              }}
              placeholder={'claude --bg "Fix {repo}#{issue}: "{title}'}
              className="mt-1 w-full rounded-md border border-zinc-200 bg-white px-3 py-2 font-mono text-sm shadow-sm focus:outline-none focus:ring-1 focus:ring-zinc-400 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-50"
            />
            <p className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
              A ticket page fills this command and copies it to the clipboard. Explorer never runs it.
              Leave it empty to hide the button. Placeholders: <code>{'{repo}'}</code>, <code>{'{issue}'}</code>,{' '}
              <code>{'{title}'}</code>, <code>{'{cwd}'}</code>. Explorer quotes {'{title}'} and {'{cwd}'} itself, so
              put them outside quotes, for example <code>{'claude --bg "Fix {repo}#{issue}: "{title}'}</code>.
            </p>
            {/* R130 S1: quotes alone do not stop cmd.exe or PowerShell, so the
                help names the characters that Explorer keeps. */}
            <p data-testid="start-session-safe-chars" className="mt-2 text-xs text-zinc-500 dark:text-zinc-400">
              Quotes alone do not make a value safe in every shell (cmd.exe and PowerShell read them differently).
              So Explorer keeps only letters, digits, spaces, and <code>{'- _ . , : / # @ + ='}</code> in{' '}
              {'{title}'} and {'{cwd}'}; {'{cwd}'} also keeps <code>{'\\'}</code> and <code>~</code>. It removes the
              other characters from {'{title}'}, and leaves {'{cwd}'} empty when the path has one.
            </p>
            {placeholdersInQuotes(startDraft ?? startSessionCommand) && (
              <p role="alert" data-testid="start-session-quote-warning" className="mt-2 text-xs text-amber-700 dark:text-amber-400">
                Put {'{title}'} and {'{cwd}'} outside quotes: Explorer quotes them.
              </p>
            )}
          </section>

          {/* Data Section */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <Database className="h-5 w-5" />
              Data
            </h2>
            <div className="space-y-3">
              <div>
                {/* Phase 1 a11y: not a form control header; <label> with
                    no associated control is invalid. Render as <div>. */}
                <div className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
                  Data Directory
                </div>
                <p className="mt-1 font-mono text-sm text-zinc-600 dark:text-zinc-400">
                  {config?.data_dir || 'Loading...'}
                </p>
              </div>
              <div>
                <div className="text-sm font-medium text-zinc-700 dark:text-zinc-300">
                  Total Conversations
                </div>
                <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
                  {stats?.conversation_count !== undefined ? stats.conversation_count.toLocaleString() : 'Loading...'}
                </p>
              </div>
            </div>
          </section>

          {/* About Section */}
          <section className="rounded-lg border border-zinc-200 p-5 dark:border-zinc-800">
            <h2 className="mb-4 flex items-center gap-2 text-lg font-medium text-zinc-900 dark:text-zinc-100">
              <Info className="h-5 w-5" />
              About
            </h2>
            <div className="space-y-2 text-sm text-zinc-600 dark:text-zinc-400">
              <p>
                <strong className="text-zinc-900 dark:text-zinc-100">Claude Explorer</strong> - Browse and export your Claude conversations
              </p>
              {config?.version && (
                <p data-testid="about-version">Version {config.version}</p>
              )}
              <a
                href="https://github.com/rpeck/claude-explorer"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-blue-600 hover:underline dark:text-blue-400"
              >
                View on GitHub
                <ExternalLink className="h-3 w-3" />
              </a>
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}
