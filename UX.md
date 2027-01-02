# Claude Explorer — UX Contract

This document is the contract for how the Claude Explorer UI behaves. It
describes every UX rule the app is expected to satisfy. Code that changes UI
behavior MUST keep this document accurate. Tests for new UI behavior should
fail first against this document, then pass when the code lines up.

The conventions used below:

- **MUST** / **MUST NOT** are normative.
- "Pane" = one of the three top-level UI surfaces (sidebar, conversation,
  search panel).
- "Cmd+X" means Cmd on macOS, Ctrl on Windows/Linux. The handler accepts
  either modifier; UI hint glyphs render the platform-correct symbol.
- Where this document says "future" or "planned", the rule is the target
  contract; the code may not yet match. New work should converge on this
  document, not the other way around.

---

## 1. Three-pane layout + focus model

The app has exactly three first-class panes:

1. **Sidebar (list)** — left rail. Conversation list, source / workspace /
   sort filters, refresh button, settings link.
2. **Conversation pane (detail)** — center. The currently-open conversation,
   its messages, and per-conversation actions (export, copy, pin).
3. **SearchPanel (search)** — right overlay. Sliding panel for full-text
   search and bookmarks. Always mounted; slides off-screen via
   `translate-x-full` when closed so React Query state and input focus
   survive open/close cycles.

### `focusArea` state machine

`focusArea` lives in `KeyboardNavigationContext` and takes one of four
values:

```
type FocusArea = 'list' | 'detail' | 'search' | 'none'
```

State transitions:

| From  | Trigger                                  | To       |
|-------|-------------------------------------------|----------|
| any   | Click anywhere in sidebar                | `list`   |
| any   | Click anywhere in conversation pane      | `detail` |
| any   | Click any message                        | `detail` |
| any   | Cmd+F (focus search input, opens panel)  | `search` |
| any   | Cmd+K when panel was closed              | `search` |
| `list`| Right arrow, Enter on a row              | `detail` |
| `detail`| Left arrow                              | `list`   |
| `detail`| Esc, `navSource === 'list'`             | `list`   |
| `detail`| Esc, `navSource === 'search'`           | `search` (panel re-opens if closed) |
| `search`| Esc when query is empty                 | panel closes; `focusArea` becomes whatever `navSource` implies for the active match message |
| `search`| Esc when query is non-empty             | clears query first; second Esc closes |
| `list`/`detail` | Tab                              | toggles between `list` ↔ `detail` (Tab never selects `search`) |
| `search`/`none` | Tab                              | jumps to `list` |

`navSource` is `'list' | 'search'` and records which pane initiated the
most recent navigation INTO the detail view, so Escape returns the user to
the right place. Navigations driven by clicking a search result MUST set
`navSource = 'search'`; navigations driven by sidebar Enter / right-arrow
MUST set `navSource = 'list'`.

### Active-pane visual

The pane whose `focusArea` is current renders a subtle inset ring
(`ring-2 ring-inset ring-blue-500/50`). All panes set their own ring
condition; nothing else paints the ring.

---

## 2. Keyboard shortcuts

All global shortcuts are owned by `useKeyboardShortcuts.ts`. Components
MUST NOT register their own global keydown handlers; lightbox is the only
exception (it owns its keys while open — see Section 14).

### Universal (both keyboard modes)

| Key                | Action                                                                 |
|--------------------|------------------------------------------------------------------------|
| Cmd+F              | Focus search input. Opens panel if closed. NEVER closes the panel.    |
| Cmd+K              | Toggle SearchPanel (open ↔ closed).                                    |
| Cmd+G              | Next match. Focus stays in the search input; conversation scrolls to and highlights the match. |
| Cmd+Shift+G        | Previous match.                                                       |
| Esc (panel open)   | First press: clears non-empty query OR closes the panel. After close, focuses the active-match message (single press from input). |
| Enter (in input)   | Opens the active match (or first result if none active). Panel stays open. |
| Cmd+R              | Refresh conversation list (invalidates the conversations query). Browser refresh is preempted. |
| Cmd+C              | Copy focused message as Markdown (detail pane only, only when no text selection exists; otherwise the OS copy runs). |
| Tab                | Rotate `list` ↔ `detail`. From `search`/`none` → `list`. Tab never selects `search`. |
| ?                  | Open the keyboard help modal.                                          |
| Arrow Up/Down      | Move selection in the active pane (list or detail).                   |
| Arrow Right (list) | Open selected conversation; focus → `detail`; selects first message.  |
| Arrow Left (detail)| Focus → `list`.                                                        |
| Enter (list)       | Same as Arrow Right.                                                  |
| Esc (detail)       | Returns to whichever sidebar initiated the navigation (`navSource`).   |
| u / a              | Detail pane: next user / next assistant message.                      |
| U / A              | Detail pane: previous user / previous assistant message.              |
| g                  | Detail or list: top of the current pane.                              |
| G                  | Detail or list: bottom of the current pane.                           |

### Vim mode (default)

In addition to the universal keys above:

| Key      | List pane                          | Detail pane                       |
|----------|------------------------------------|-----------------------------------|
| j        | Next item                          | Next message                      |
| k        | Previous item                      | Previous message                  |
| g        | First item                         | First message                     |
| G        | Last item                          | Last message                      |
| Ctrl+d   | (n/a)                              | Page down (10 messages)           |
| Ctrl+u   | (n/a)                              | Page up (10 messages)             |
| /        | Focus the sidebar title-search input | (n/a)                           |

### Emacs mode

| Key      | List pane                          | Detail pane                       |
|----------|------------------------------------|-----------------------------------|
| Ctrl+n   | Next item                          | Next message                      |
| Ctrl+p   | Previous item                      | Previous message                  |
| Alt+<    | First item                         | First message                     |
| Alt+>    | Last item                          | Last message                      |
| Alt+n    | (n/a)                              | Page down (10 messages)           |
| Alt+p    | (n/a)                              | Page up (10 messages)             |
| Ctrl+s   | Focus the sidebar title-search input | (n/a)                           |

### Input-focus rules

- Global shortcuts are suppressed when typing in any `<input>`,
  `<textarea>`, `<select>`, or `contentEditable` element.
- An input MAY opt back into specific shortcuts (Cmd+K, Cmd+F, Cmd+G,
  Cmd+Shift+G, Esc) by setting `data-allow-shortcuts` on itself or any
  ancestor. The SearchPanel's input does this so its own navigation keys
  still fire while it holds focus.
- Cmd-modified shortcuts (Cmd+R, Cmd+C, Cmd+K, Cmd+F, Cmd+G,
  Cmd+Shift+G) ALWAYS run; they're checked before the input-focus guard.

### Focused controls

A button, a link, a menu, a tree, or a dialog that has the keyboard focus
keeps its keys. The list keys (arrows, Enter, `j`/`k`, `g`/`G`, Ctrl+n/p,
Alt+< and Alt+>) do not act then.

- **In the sidebar**, a focused control keeps only Enter (and Space). The
  other list keys still move the selection, and they take the focus from the
  control, so the next Enter opens the selected row.
- **On a conversation page**, while the Conversation Pane is the focus area,
  the detail keys act also when a button in the pane has the focus. Left,
  Esc, and Tab back to the list take the focus from that button.
- **Enter on a focused Conversation List row** opens that row, also when
  another row is the selected one.
- **The title-search keys** (`/`, Ctrl+s) always act.
- A key that a control has already handled (`preventDefault`) does nothing
  more.

---

## 3. Search-scope pin

The user can pin search to a single conversation or project, so Cmd+G and
the SearchPanel results stay in scope.

### URL representation

The pin is encoded in the URL as a single query param:

- `?pin=conv:<conversation-uuid>` — pin one conversation.
- `?pin=project:<project-path-or-slug>` — pin a whole project.

### Persistence rules

- Pin is sticky across browser reload (URL is the source of truth).
- Pin survives switching to a different conversation in the sidebar.
- Pin survives closing and re-opening the SearchPanel.
- Pin is **per-tab**, not per-user. Two tabs may have different pins.

### Clearing the pin

The pin MUST be cleared by exactly one of:

- The user clicks **Unpin** in the conversation header pin dropdown.
- The user types into the sidebar's "Search titles..." input. (Typing
  there expresses broadening intent, so an active pin MUST be cleared as
  soon as the input value changes.)

The pin is NOT cleared by closing the panel, switching conversations, or
navigating with arrow keys.

### Pin button (conversation header)

- Lives in the conversation header next to the title.
- Opens a dropdown with three items, in this order:
  1. **Pin this conversation**
  2. **Pin this project**
  3. **Unpin** — always rendered in the dropdown (the divider + button
     are NOT conditional on an active pin). When no pin is active, the
     button is disabled (`opacity-50`, `cursor-not-allowed`, and the
     native `disabled` attribute so clicks are ignored). This keeps the
     Unpin affordance discoverable so users learn the gesture before
     they need it.

### Cmd+G honors the scope

When a pin is active, Cmd+G / Cmd+Shift+G wrap within the pinned
scope. Cross-conversation jumps are limited to the pinned conversation
or pinned project's conversations.

---

## 4. SearchPanel chip

When a pin is set, a dismissible blue pill chip appears immediately below
the SearchPanel input:

```
[ In: <Conversation Title> × ]
```

- Background: blue-100 / dark blue-900; border: blue-300.
- The chip's `×` MUST clear the pin (same effect as Unpin).
- The chip's label MUST reflect the pinned scope:
  - `In: <Conversation Title>` for `pin=conv:...`
  - `In: <Project Name>` for `pin=project:...`

### Empty results in scoped mode

If the query returns zero matches AND a pin is active, render a
call-to-action below the empty-state message:

```
Unpin and search all →
```

Clicking it MUST clear the pin and re-run the search across everything.

### Empty results limited by a sidebar filter

The sidebar filters limit the search too, and the control wins: with
results, nothing changes. When the query returns zero matches, the empty
state names each sidebar filter that limits the search (issue #80).
Before 1.2.0 it named only the pin. A search under the source "Codex" for
a word in a Claude Code session then looked like a broken search.

- **The line:** `Search limited by <parts>.`, directly below "No matches
  for ..." and above every button.
  The parts are joined with " and ", like the Conversation List empty
  state. Each part shows only when its filter is on:
  1. `source "<label>"`: the source filter has a value other than all.
     The label comes from the source registry, for example "Codex".
  2. `workspace "<name>"`: a workspace is selected. A workspace with no
     name shows `Workspace (<first 8 chars of the id>)`, like the sidebar.
  3. `filter "<name>"`: the active named filter removes at least one
     conversation. A filter that passes every conversation is not named.
  4. `hidden tool calls`: Show Tools is off.
  5. `hidden Code Mode runs`: Show Code Mode is off, and the archive holds
     at least one Code Mode run (issue #90).
     - The user then knows that hidden content might match and can widen
       the search, even when no run holds the word.
     - A user who never ran Code Mode never sees this part.
     - The search response carries `has_code_runs`, for the whole archive,
       not the query or its scope. The index answers it with one check of
       its `conversations` table. Before the index is ready, a scan of the
       conversations stops at the first run.
- **The buttons:** one per part, in the same order, after the pin button.
  - "Search all agents" sets the source filter to all.
  - "Search all workspaces" sets the workspace to all.
  - "Clear active filter" clears the active named filter.
  - "Search tool calls too" turns Show Tools on.
  - "Search Code Mode runs too" turns Show Code Mode on.
- Each button changes the same state as the sidebar control. The sidebar
  shows the change, and the search runs again.
- The pin keeps its own text and button. The line does not repeat it.
- With no filter on, the empty state shows only "No matches for ...".

### Live region

An `aria-live="polite"` region announces "Match N of M" each time the
active match changes (Cmd+G, Cmd+Shift+G, Enter, click on a result). The
region is visually `sr-only` but reachable to screen readers.

### A hit inside a tool call or a tool result

Every search hit is navigable, from the user or from Claude. Claude Code
stores tool results as user rows, so a "You" hit can be a tool result.

- **Show Tools controls the search.** With Show Tools off (the default),
  the search looks only at the text of user and assistant messages and at
  titles. A word that is only in a tool call or a tool result is not a hit.
- With Show Tools on, the search also looks inside tool calls and tool
  results.
- Turning Show Tools on or off runs the search again.
- Thinking blocks are never searched.
- With Show Tools off, no hit reveals a tool block. With Show Tools on, the
  tool blocks that hold the match expand, and the others stay as they are.
- History: from 2026-10-21 to 2026-11-20, the search always included tool
  content, and Show Tools off revealed only the matching block (issue #84
  reversed this).
- With Show Tools on, if no tool block holds the query text (the server's
  search stems words, so "running" can match "run"), all the tool blocks
  of the bubble expand.
- Code: `frontend/src/contexts/SearchPanelContext.tsx`,
  `frontend/src/components/search/toolReveal.ts`.

### The user's click or scroll wins over a search jump

A jump to a search hit centers the hit, then re-checks the position at
250, 750, and 1250 ms and re-centers it if a row above changed height
(`scrollBubbleIntoView`). The user's own action ends those re-checks:

- **A click on a bubble, or a manual wheel or touch scroll**, records
  "demonstrated focus" (`markDemonstratedFocus`). It also cancels the
  pending re-checks. Before 2026-10-23, a click within about a second
  of a jump was undone: a re-check scrolled back to the hit.
- The same demonstrated focus keeps a later search refetch (for example
  a Show Compactions toggle) from jumping back to the first match.
- Cmd+G, a new query, or another conversation starts navigation again.
- **The newest search jump wins.** A jump either scrolls straight to a
  rendered bubble, or sets `?highlight=` and scrolls once the bubble
  renders. A `?highlight=` that an older jump set is dropped when a newer
  jump starts (`lib/searchNavigation.ts`). Before 2026-10-23, on a slow
  machine, two jumps 50 ms apart could end on the older hit. A pasted
  link or a bookmark is not a search jump, so it always works.

---

## 5. Sidebar dim (out-of-scope rows)

When a pin is active, conversation rows in the sidebar that are NOT in the
pinned scope render at `opacity-40` (40%).

- The dim level matters: it MUST be visually distinct enough that the user
  can tell at a glance what's in vs. out of scope. 40% is the target.
- In-scope rows render at full opacity.
- The dim is purely visual; out-of-scope rows are still clickable. Clicking
  one navigates to that conversation but does NOT clear the pin (typing in
  the search input is the only way to broaden, per Section 3).

---

## 6. Sidebar title-search

The sidebar input above the conversation list:

- Placeholder text: **"Search titles..."**.
- Filters on the conversation `name` OR the conversation `project_path` /
  `project_name`. It MUST NOT filter on message body / summary content —
  message search lives in the SearchPanel (Cmd+K).
- Typing in this input MUST clear any active scope pin (signals broadening
  intent — see Section 3).
- Stays in sync with the URL `q` parameter; deep-links and back/forward
  both reflect the current value.
- Keyboard: in Vim mode, `/` focuses this input from the list pane. In
  Emacs mode, `Ctrl+s` does the same.

---

## 7. Tool-placeholder hiding

The literal string

```
This block is not supported on your current device yet.
```

is what Claude Desktop emits in place of tool calls and artifacts that
its current renderer cannot display. We surface it consistently across
every export path and the in-app viewer — but the viewer and the
exports diverge intentionally on _how_ they handle it:

- **Conversation viewer (`frontend/src/components/message/MarkdownRenderer.tsx`)**
  - The strip is **fenced-aware**: when the placeholder is inside a
    fenced code block (the canonical Claude Desktop shape), it is
    **not** stripped. Instead the fenced-code renderer detects it and
    swaps in the friendly inline badge "Tool call or artifact not
    captured in export." The badge is shown regardless of the
    Tools-visibility toggle, because it is a breadcrumb for missing
    content, not a captured tool call.
  - Outside a fence (mid-paragraph or as a bare line) the literal
    string is stripped wherever it appears. Lines that contained
    nothing but the placeholder are dropped entirely so we don't leave
    phantom blank paragraphs; runs of 3+ newlines collapse back to a
    single paragraph break.
- **Single-file Markdown export (`backend/export.py:filter_tool_placeholders`).**
- **Markdown bundle export (CommonMark and Obsidian).**
- **PDF export.**
- **The MCP server's exported markdown.**

The frontend constant `TOOL_PLACEHOLDER` and the backend's
`filter_tool_placeholders` MUST stay textually in sync on the
placeholder string itself. The viewer's strip behavior intentionally
goes further than the backend regex (mid-paragraph hits + fenced-block
preservation for the badge); the exports are a flat regex by design.

---

## 8. Markdown export dialog

Clicking the **Markdown** button in the conversation header opens a dialog
(modal) with three radio modes:

1. **Inline single .md** — one self-contained Markdown file. Images stay
   as backend URL references (`/api/cc-image?path=...`). Default for
   first-time users.
2. **Bundle CommonMark (.zip)** — zip with `conversation.md`, an
   `images/` directory, and an `attachments/` directory. Image refs in
   the markdown use relative paths like `![alt](images/x.png)`. File
   works without the local backend running.
3. **Bundle Obsidian (.zip)** — same shape as CommonMark, but image refs
   use Obsidian wikilinks: `![[images/x.png]]`.

Dialog rules:

- The dialog MUST pre-select the user's saved preference (sticky across
  exports).
- An optional **"Save as default"** checkbox writes the choice back to
  preferences when checked.
- An **Export** button kicks off the download with the selected mode.
- Cancel / Esc closes the dialog without changing state.
- The dialog is the only entry point for export-mode choice; the
  Markdown button MUST NOT silently re-export with the last mode without
  showing the dialog.

PDF export is a SEPARATE button (Section 9), not a fourth mode.

---

## 9. PDF export

- Its own button in the conversation header, next to Markdown.
- One-click: clicking it generates the PDF and starts the download
  (no dialog).
- The PDF MUST embed images. It uses WeasyPrint's `url_fetcher` hook to
  resolve `/api/cc-image?...` and `/api/<org>/files/...` URLs from the
  local disk. Network fetches inside WeasyPrint MUST NOT be required.
- Tool placeholders are filtered (Section 7).
- Filename matches the conversation title via the same `sanitizeFilename`
  helper used by Markdown export.

---

## 10. Settings persistence

Preferences are persisted **server-side**, not in the browser, so they
are consistent across browsers / devices that point at the same backend.

### Storage location

`~/.claude-explorer/preferences.json`. Atomic writes (write to temp file
then `rename`).

### Access pattern

- Backend exposes:
  - `GET /api/preferences` — full preferences object.
  - `PATCH /api/preferences` — deep-merge update; only the keys the
    client sends are touched.
- Frontend hook: `usePreferences()` (planned). Exposes a typed view plus
  setters that PATCH on change.

### Migration from localStorage

The app historically stored prefs in `localStorage`. During the
server-side migration:

- `usePreferences()` does **dual-read** at startup: server first, then
  fall back to `localStorage` if the server returns 404 / empty.
- On first successful server read, the hook seeds the server with the
  existing localStorage values via PATCH.
- On every write, the hook does **dual-write**: PATCH to the server, and
  also write to `localStorage` so any code that hasn't migrated yet
  still sees the latest.
- A migration marker `prefs_migrated_v1=true` is set in `localStorage`
  after the first successful seed. This prevents two open tabs from
  racing each other into double-seeds.

`localStorage` is **fallback only** post-migration; the server is the
source of truth.

### Per-tab vs. per-user

- The scope **pin** is per-tab (URL state — Section 3).
- The list's project or path filter is per-tab too (URL state).
- Everything else (theme, keyboard mode, sort, group-by-project, "show
  empty sessions", the recent-sessions filter, show tool calls, markdown
  export default, search panel context size / sort, right-pane tab) is
  per-user.

### Include internal runs in search and MCP (issue #46)

- **Key:** `includeInternalRuns` in `preferences.json`. Only a JSON `true`
  turns it on; a missing key, another value, or a broken file means off.
  Default: off.
- **What it covers:** the runs that an agent starts by itself: Claude Code
  compactions (`acompact-*`) and side questions (`aside_question-*`), also
  inside a Cowork session, and Codex compact threads. One toggle, the same
  for every source. Codex review threads are rows of the list, so search
  always covers them.
- **Off:** search leaves internal runs out, and the index holds no rows for
  them. The MCP tools do not list or open them.
- **On:** search finds them, each as an agent of its session (a Codex compact
  thread as its own thread). In MCP, `get_session_outline` of a session lists
  them in `internal_runs`, and `get_session_outline`, `get_messages`, and
  `export_session` accept their `agent_id`.
- **Not covered:** the Activity page shows internal runs whatever the toggle
  is (§23), and their pages open and export.
- **The control:** the Settings page, section "Search", one checkbox
  "Include internal runs in search and MCP" with the help text of
  `PLANS/contracts/46-phase1/ui-words.md` §5.
- **A change:** search and MCP follow it at once, because each query and each
  tool call reads the setting. The PATCH or PUT that changes it also starts a
  drift pass, which adds or drops the rows. Once the server saved it, the
  page marks the Search Pane's cached results stale, so the pane searches
  again.
- **A refused write** (corrupt `config.json`: 503; cloud-sync gate: 409):
  the checkbox keeps the local choice, as every setting does, and the
  app's banner for that gate says why nothing was saved. The search caches
  stay as they are.
- The backend reads it through `backend/preferences_store.py` (no FastAPI),
  so the watcher and the MCP server read the same setting.

---

### The About section

The last section of the Settings page.

- **Version:** "Version 1.1.6". It comes from `version` on `/api/config`,
  which is `mcp_server.__version__`. A user can see which release runs,
  for example after `uv tool upgrade`. A server from before 2026-10-21
  sends no version; then the line is not shown.
- **View on GitHub:** links to `https://github.com/rpeck/claude-explorer`.

## 11. Image fallback + auto-reload

Inline images go through one fallback layer before showing the
"image unavailable" tile.

### `<img onError>` retry

When an `<img>` fails to load:

1. The first error retries once via the **permanent-cache** endpoint for
   that image's source.
2. If the cached fetch also fails, the component shows the fallback tile.

The retry MUST be one shot per image; an infinite reload loop would
hammer the backend on broken paths.

### Fallback tile

The "image not in cache" placeholder (CC marker images and inline image
content blocks):

- Dashed border (`border-dashed border-zinc-300`).
- `ImageOff` icon from lucide-react.
- Visible label: `"Image not in cache: <file_name>"` (the filename
  segment is `font-mono`).
- Clickable (opens the lightbox at this image's index, which then shows
  "Image unavailable" — matches Section 14's behavior so the user still
  has a way to navigate siblings).
- `aria-label`: `"Image not in cache: <file_name>"`.
- `title` tooltip explains the most common root cause:
  `"Original was rotated by Claude Code; this image was not present at
  fetch time, so we couldn't cache it."`

The clearer copy + tooltip exist because users were reading the bare
filename + broken-image styling as an app bug rather than a known
limitation of CC's image-cache rotation.

### Permanent cache locations

- **Claude Code marker images** (`[Image: source: /...]` markers in chat
  text) cache to:
  ```
  ~/.claude-explorer/cc-images/<conv-uuid>/<sess>--<N>.<sha8>.png
  ```
- **Claude Desktop attachments** (uploaded files) cache to:
  ```
  ~/.claude-explorer/files/<conv-uuid>/<file-uuid>/<file_name>
  ```

Both locations are managed by the backend. The frontend never writes to
them directly; the cache is filled by the fetch pipeline and by lazy
hydration on first request.

---

## 12. Keyboard mode (Vim or Emacs)

The user picks one of two modes in **Settings → Keyboard mode**. The
choice is persisted (Section 10) and applied globally.

- **Vim** is the default for new users.
- All bindings are listed in Section 2 above. Both modes share the
  universal keys (Cmd+F/G/K, arrows, ?, Tab, Cmd+R, Cmd+C, u/a/U/A,
  g/G).
- Vim adds `j/k`, `g/G`, `Ctrl+d/Ctrl+u`, `/`.
- Emacs adds `Ctrl+n/p`, `Alt+</>`, `Alt+n/p`, `Ctrl+s`.
- The keyboard help modal (`?`) renders the bindings for the user's
  active mode.

Mode changes take effect immediately; no reload needed.

---

## 13. Click-to-focus

Mouse clicks ALWAYS update `focusArea`:

- Click anywhere on the sidebar background (including its scroll area
  but outside an interactive control) → `focusArea = 'list'`.
- Click anywhere on the conversation pane background → `focusArea =
  'detail'`.
- Click a row in the sidebar → `focusArea = 'list'`, plus selects the
  row.
- Click a message bubble → `focusArea = 'detail'`, plus selects the
  message.
- Click inside the SearchPanel (any control) → `focusArea = 'search'`.

The pane background click handler MUST NOT swallow clicks on interactive
children. Buttons, links, inputs continue to fire normally; the pane
just records its focus afterwards via event bubbling.

---

## 14. Image lightbox

Clicking an inline image opens a full-screen lightbox.

### Scope

- The lightbox shows **every image in the current conversation** in
  document order (top to bottom, message after message). Arrows walk
  the entire conversation, not just the current message.
- This applies to both Claude Desktop attachments (`ImageFile`) and
  Claude Code marker images (`[Image: source: ...]` resolved via
  `/api/cc-image`).

### Keys (lightbox-local; preempt globals while open)

| Key       | Action                                          |
|-----------|-------------------------------------------------|
| Esc       | Close.                                          |
| ←         | Previous image in the conversation.             |
| →         | Next image in the conversation.                 |
| d         | Download the current image.                     |
| o         | Open the original asset in a new browser tab.   |

While the lightbox is open it OWNS the keyboard. Cmd+G, j/k, Ctrl+n/p,
and the rest of the global bindings DO NOT fire. The lightbox closes
via Esc, the close button, or clicking the backdrop; on close, focus
returns to the thumbnail that opened it.

### No zoom/pan in v1

Fit-to-viewport via `object-contain` handles 90% of cases. For pixel-
accurate inspection the user clicks "Open original" and the browser's
native viewer takes over.

---

## 15. Bookmarks

Bookmarks are persisted **server-side** at `~/.claude-explorer/bookmarks.json`.

### Endpoint

`/api/bookmarks` (router: `backend/routers/bookmarks.py`):

- `GET /api/bookmarks` — list all bookmarks.
- `POST /api/bookmarks` — create.
- `PATCH /api/bookmarks/{id}` — update note.
- `DELETE /api/bookmarks/{id}` — remove.

Each bookmark stores `{conversation_id, message_uuid, source, note,
snippet, created_at}`, and for a message of a subagent transcript also
`agent_id` and `agent_description` (issue #96; the description is a
snapshot, like the snippet).

- A set `agent_id` must match `^[A-Za-z0-9_-]{1,64}$`, else 422. The route
  does not look the agent up: a bookmark can outlive its file.
- Identity is `(conversation_id, agent_id, message_uuid)`. A bookmark from
  before #96 has no `agent_id` and is a bookmark on the session.

### UI

- A **star icon** lives on each message bubble (visible on hover, always
  visible when bookmarked). Clicking toggles the bookmark for that
  message.
- The right-pane tab strip in the SearchPanel has a **Bookmarks** tab
  next to **Search**. Selecting it renders `BookmarksPanel` instead of
  the search UI. Selection is persisted via `rightPaneTab` in settings.
- Bookmarked messages get a small star badge inline so the user can spot
  them while scrolling the conversation.
- **On an agent page** (§19), the star and the `b` key bookmark the message
  with the agent. The same message uuid on the session and on an agent are
  two bookmarks.
- In the Bookmarks tab, a bookmark on an agent shows the agent's
  description, else "Agent <id>". A click opens the agent page at the
  message (`/conversations/<session>/agents/<agent>?m=<message>`). The
  Markdown export names the agent the same way and links to the agent page.

---

## 16. Conversation header: copy buttons

You often need a session's name or one of its paths somewhere else: in a
terminal, a note, or a message. Every value in the Conversation Pane
header has a one-click copy button, so you never select a long path by
hand. A control works the same for every item in its scope, so all the
buttons follow the same rules.

| Value | Shows when | Where | Tooltip |
|---|---|---|---|
| Session name | The session has a name | Icon only, after the title, before the pin button | "Click to copy session name" |
| Session UUID | Every source but Codex and Antigravity | **Details**, after "Session ID:" | "Click to copy UUID" |
| Thread ID | Codex sessions (the session UUID; `codex resume <id>` takes it) | **Details**, after "Thread ID:" | "Click to copy thread ID" |
| Codex name | Codex sessions that Codex named; else the text "none" and no button | **Details**, after "Codex name:" | "Click to copy Codex name" |
| Codex home | Codex sessions | **Details**, after "Codex home:" | "Click to copy Codex home" |
| Conversation ID | Antigravity conversations (the Antigravity id; `agy --conversation <id>` takes it) | **Details**, after "Conversation ID:" | "Click to copy conversation ID" |
| Antigravity home | Antigravity conversations | **Details**, after "Antigravity home:" | "Click to copy Antigravity home" |
| Interface | Antigravity conversations with a `source_interface` ("CLI" or "desktop", the home it came from, plan A5) | **Details**, after "Interface:" | "Click to copy interface" |
| File path | The API gives one | **Details**, after "File:" | "Click to copy file path" |
| Project path | Claude Code sessions | **Details**, after the folder icon and "Project:" | "Click to copy project path" |
| Git branch | Claude Code sessions with a branch | **Details**, after the branch icon and "Branch:" | "Click to copy git branch" |
| Sandbox path | Cowork sessions | **Details**, after "Sandbox path:" | "Click to copy sandbox path" |

Rules:

- A button MUST copy the exact value from the API, with nothing added or
  removed. A path that the header truncates is still copied in full; a
  Windows path is copied as the API returns it.
- The Codex home shows as `~/...`, but its button copies the absolute
  path (plan D14). The Antigravity home works the same way (#170).
- The "Conversation ID:" row of an Antigravity conversation has "Show in
  Activity", like the "Thread ID:" row of a Codex thread (§19, "The agent
  page").
- An unnamed session MUST NOT get a title copy button. Its title shows
  "Untitled", which is not its name.
- The title copy button shows only the icon, and its accessible name is
  "Copy session name". The title itself stays plain, selectable text: a
  heading that copies on click would surprise the user.
- The other buttons show the copy icon, then the value in a monospace
  font. Every value in **Details** has a label in front of it, for
  example "Project:", because the label says what the value is. The
  folder icon and the branch icon stay in front of their labels.
- A button copies the value only, never its label.
- After a successful copy, the copy icon changes to a green check mark
  for 2 seconds. A second click restarts the 2 seconds.
- If the clipboard write fails, an error toast says so, for example
  "Failed to copy project path to clipboard.", and no check mark shows.
- Each button has its own check mark; a click on one button never clears
  another.
- The check mark belongs to the value that was copied. The Conversation
  Pane stays mounted when you open another conversation, so:
  - opening another conversation MUST clear the check mark at once;
  - a clipboard write that finishes after you opened another
    conversation MUST NOT show the check mark on the new value.

Implementation: `CopyValueButton`
(`frontend/src/components/conversation/CopyValueButton.tsx`) owns each
button's state. It reads no context (CLAUDE.md, "Performance Work",
rule 1). Plan: `PLANS/2026.10.28-header-copy-buttons.md`.

**Notices.** Below the **Details**, above the messages, the header lists
the conversation's `notices` (`NoticeList.tsx`), one line each, in the
order of the API. A Codex session can have notices such as
"incomplete: <reason>" or "Imported from Claude Code": they tell you that
the viewer may not show the whole history. A session with no notices
shows nothing.

**Antigravity system messages and checkpoints (#170).** Antigravity
writes `SYSTEM_MESSAGE` and `CHECKPOINT` steps into a conversation. Each
shows at its place among the messages as a muted, folded row, like the
rows that Claude Code wrote (§17), labelled "System message" or
"Checkpoint". Click the label to open its text. The exports and MCP use
the same labels.

**Antigravity conversations that Explorer cannot read (#170).** Community
reports say that older versions of the Antigravity IDE keep a conversation
only as a `conversations/<id>.pb` file, sometimes encrypted, with no step
log. No recording showed one. Explorer handles any `.pb` file in a home
whose conversation has no step log this way.
Explorer keeps a copy of that file in the archive (`raw/<id>.pb`) and
never deletes it. When the file changes, the old copy stays as
`.sync/raw/<id>.rev-<n>.pb`, which never leaves this machine.

- The list shows the conversation as a row. Its title is the summary's
  title, else the summary's preview, else "Antigravity conversation <first
  8 characters of the id>".
- Its viewer shows only the notice "Explorer cannot read this
  conversation's format. Its file is kept in the archive."
- Search has no text of it to find.

**History links (issue #46).** A fork or a continuation goes on from
another conversation. To follow the work, the **Details** link the two
both ways, for Claude Code and Codex (`ConversationLinkRows` in
`SubagentLinks.tsx`):

- **"Forked from"** links a fork to its source; the source's **"Forks"**
  row links to each of its forks. A Claude Code fork is a `/branch` copy
  (`forkedFrom`); a Codex fork is a thread with `forked_from_id` and no
  spawn evidence.
- **"Continued from"** and **"Continued in"** link a Claude Code session
  and the session that its `continued-in` record names. They never say
  "fork".
- A link shows the title of the other conversation, or its id when the
  title is empty. A click opens it in the Conversation Pane, at the fork
  point when the backend knows it.
- The backend fills both ends of each link (`fork_of`, `forks`,
  `continued_from`, `continued_in`), so the header makes no other call.
- A Codex subagent thread and an Antigravity subagent conversation link
  to their parent through the breadcrumb above the title (§19), not
  through these rows.

When Explorer can rebuild the history of a compaction, a rollback, or a
history base, the session shows no "incomplete:" notice for it. A
history base that is not in the archive keeps the notice
"incomplete: history_base missing".

A Codex tool call that has no item (for example a failed `apply_patch`)
shows as a tool call with its output, at its place in the turn. Show Tools
hides and shows it like any other tool call. Before 1.2.0 the viewer and
search left out such a call. The outer code-mode `exec` is a Code Mode run
(§18), not a tool call.

---

## 17. Commands, Claude Code's own rows, and the model of each reply

You read a session to know what happened, and to judge each reply. The
Conversation Pane shows what each command printed, which rows Claude
Code wrote itself, and which model wrote each reply (issue #52).

**The output of a slash command.**
- The output shows under its command, in a monospace block labelled
  "Claude Code". The program answered, not a model, so the label is not
  "Claude".
- The output is part of the command's marker (`command_output`), so the
  list's message count does not change.
- ANSI escape codes are removed; the text stays.
- Output longer than 20 lines shows the first 20 lines and a **Show all**
  button.
- stderr output shows in the same block, marked as an error ("Claude Code
  (error)").
- Older Claude Code writes the command as user rows; newer Claude Code
  writes `system` rows of subtype `local_command`. Both give the same
  marker.
- `/compact` keeps its own compact marker.
- The Markdown, PDF, and bundle exports and "Copy as Markdown" show the
  command and its output. An argless marker with no output (for example
  `/clear`) stays out of the exports, as before.

**Rows that Claude Code wrote.**
- A `!` shell command and its output show as one block labelled "Shell",
  in monospace, with no "You" label.
- A task notification, a bash notification, a scheduled task, or a system
  reminder shows as a muted, folded row labelled with its kind, for
  example "Task notification". Click the label to open it. The XML tags
  are removed.

**The model of each reply.**
- A reply is labelled with the source's assistant name and the model
  name, for example "Claude Opus 5.5", "Claude Fable 5.1",
  "Codex gpt-5.6-codex", or "Antigravity gemini-4-hydrogen-low".
- A model id that is not a Claude id shows as it is.
- A row that Claude Code made itself (model `<synthetic>`, for example an
  API error) is labelled "Claude Code".
- A reply with no model shows the assistant name alone.
- Claude Code, Cowork, and Antigravity record the model of each reply.
  When a session switches models with `/model`, the replies before the
  switch name the old model, and the replies after it name the new one.
- Claude Desktop and Codex record one model for the conversation. Their
  replies use it, and the label's tooltip says "From the conversation's
  model setting. Claude Desktop does not record the model of each reply."
  (or "Codex").
- The header badge shows the model name; its tooltip is the raw model id.
- The same name shows in the tree view, the exports, "Copy as Markdown",
  and the MCP server's `get_messages`.

Implementation: `backend/model_names.py` and its twin
`frontend/src/lib/modelName.ts`; `CommandOutputBlock.tsx`,
`ShellBlock.tsx`, and `NoticeRow.tsx` in
`frontend/src/components/message/`.

---

## 18. Code Mode runs (issue #90)

In Code Mode, Claude writes a script that makes many tool calls in one
step. Explorer shows each run as one block, so the reader sees the code,
each call with its input and output, and what went back to the model.

- **Sources:**
  - Claude Code: the `REPL` tool (CC 2.1.323 and later,
    `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`). Cowork sessions fold their runs
    the same way.
  - Codex: the `exec` tool, and the `wait` calls that continue its cell.
    `notify()` outputs join the run; a failed script's "Script error:" text
    is its error, not a value it returned.
- **Show Code Mode:** a checkbox in the conversation toolbar, next to Show
  Tools.
  - It shows only when the conversation has a run.
  - Off by default, and not persisted, like Show Tools.
  - It is independent of Show Tools: Show Tools never shows or hides a
    run, and Show Code Mode never shows or hides a tool call.
- **The block:** a dark terminal bubble.
  - The title bar: "Code Mode", the language, the status (completed,
    failed, terminated, running, unknown), the line count, "background"
    for a background script, Copy (the script), and Expand.
  - The script, highlighted (`rehype-highlight`, `github-dark`), with line
    numbers. The bubble cuts it after 15 lines; "Show all N lines" shows
    the rest.
  - The calls, numbered in order: name, input, and output. A refused call
    and a call that failed are marked.
  - "Returned to the model", "Cut output", stdout, stderr, the error, and
    the refused calls, each only when present.
    - "Cut output" is Claude Code's note when it cut a long output. It
      names the file with the uncut text. It is not part of stdout.
  - "Media returned to the model": the images and documents that inner
    calls read and that went back to the model with the run.
    - Each image shows. Each document is a download link, "Download
      document N (<media type>)".
    - A foreground run has them in its result. A background run has them
      in the event that ends it.
    - One `Poll` result can end several Claude Code scripts. Each run gets
      the media of its own event (`toolUseResult.media`, one list per
      event). Without that list, each run gets the media that its event marks
      ("image bytes moved to the REPL result"), in order. If the marks do not
      match the media, no run of that result shows media (issue #103).
    - Codex: an `exec` script that returns an image (for example from
      `view_image`) has it as a `data:` URL in its output. That URL is
      data inside the record, not a reference, so the image shows.
    - Any other URL is never fetched; its image stays the "[Image]" label.
  - A background script with no result says "Still running".
    - A background script ends with a `poll_events` record or with the
      result of a `Poll` call. Only an event with a nonce from the "authentic
      event nonces" list counts; any other `<event>` text is quoted text.
- **The overlay:** Expand opens a dialog with the tabs Script (every
  line), Calls, Data flow, and Returned. Esc closes it.
  - Data flow is a sequence diagram: one lane for the model, one for the
    script, and one per tool. Time goes down.
  - The usual reason for Code Mode is a pipe: one tool's output goes into
    another tool, and only a small result goes back to the model. Neither
    transcript records the flow, but both record every input and output.
    So when an earlier call's output text is in a later call's input, the
    diagram draws "output of call 1 → call 2" from tool to tool, and the
    call list marks "input from call 1". Only outputs of 8 or more
    characters count (`backend/code_run_flow.py`).
  - Above the diagram: "Tool output: N characters. Returned to the model:
    M characters.", and which call outputs went back to the model.
- **Links, exact or none:**
  - Claude Code names the parent run of each inner call
    (`ranByToolUseId`), so every inner call is in its run.
  - Codex names no parent. A nested call links to the one cell that is
    alive at the time. With two or more cells alive it links to none: it
    stays a tool call, labeled "made by a Code Mode script (one of N
    running)".
  - A Claude Code call with a Code Mode id and no parent field is a tool
    call, labeled "made by a Code Mode script". In 2.1.331 these are the
    script helpers (`searchTools`, id `repl_…`) and the error record that
    Claude Code adds for a failed script (id `repl-error-…`).
- **Tested on real sessions:** `backend/tests/fixtures/cc_code_mode/` and
  `backend/tests/fixtures/codex_code_mode/` hold recorded sessions (synthetic
  prompts and files, cleaned by `scripts/scrub_fixture.py`).
- **Search:** with Show Code Mode off, the search does not look inside
  runs. With it on, the script, the calls, and what the run returned are
  searchable. Turning it on or off runs the search again. A hit in a run
  shows the whole script and marks the match.
  - Cmd+G and a click on a result center the first match in the bubble,
    not the bubble. A run with a hit is often taller than the pane, and a
    centered bubble hid its match (`scrollBubbleIntoView`).
- **Exports** (Markdown, the bundle, PDF, Copy as Markdown, and Copy on a
  bubble) follow Show Code Mode: on, each run is a `javascript` block,
  its numbered calls, and what it returned; off, no run text.
  - Markdown names the media by kind ("1 image (image/png), 1 document
    (application/pdf)"). PDF shows the images and names the documents.
  - MCP `get_messages` gives each media item as a stub (type, media type,
    and size in bytes), with no bytes, as for other image blocks.
- Code: `backend/cc_code_mode.py`, `backend/codex/projection.py`
  (`_CodeMode`), `frontend/src/components/message/blocks/CodeRunBlock.tsx`,
  `frontend/src/components/diagram/SequenceDiagram.tsx`.

## 19. Subagent transcripts (issues #96 and #46)

A session can start subagents. Each agent writes its own transcript, and the
answer you need is often in one of them. Explorer opens and searches these
transcripts like a session. This section covers an agent's call, its page,
and search. §23 covers the Activity page, which shows all agents of a session
as a tree or a graph.

### Which runs count

| Kind | What it is |
|---|---|
| Agent | A run that an `Agent` or `Task` call started, a Codex subagent thread, or an Antigravity subagent conversation. |
| Workflow agent | An agent of a Claude Code workflow run. |
| Internal run | A run that the agent started by itself: a compaction (`acompact-*`), a side question (`aside_question-*`), or a Codex compact thread. |
| Ghost | An agent that a call result names, but whose transcript is not on disk. |

- **Claude Code:** an agent's transcript is in the session's `subagents/`
  folder, or (older Claude Code) in the project folder, where its first
  `sessionId` names the session.
- **Cowork:** an agent's transcript is the rows inside the session's
  `audit.jsonl`, else a transcript inside the session folder. Those rows do
  not show in the session's own messages. The call and its result do.
- **Codex:** a subagent is a thread of its own, so it is also a row of the
  Conversation List. A review, guardian-review, or memory-consolidation
  thread that names its parent is such a row too.
- **Antigravity (#170):** an `invoke_subagent` call starts a conversation of
  its own, so a subagent is also a row of the Conversation List. Its parent
  comes from, in this order: the call's result (the child's
  `conversationId`), the parent's archived `subagents/<child>.json`, or the
  child's summary row (`parent_conversation_id`).
  - The first of these that names a parent decides. When it names two
    different parents, or the link is the conversation itself or closes a
    cycle, there is no link, and the conversation is a root of its own.
  - A child of a child sits under its caller (the nesting depth can be above
    1).
  - A linked child with no title and no user text is named by its role (the
    call's `Role`, else the sidecar's role), for example "Seed Counter";
    any other conversation without them keeps "Antigravity conversation
    <first 8 of the id>".
- **Left out:** a file whose real path is outside the session's project
  folder (a symlink that points elsewhere).
- **Kept after Claude Code deletes it:** Explorer reads the live files and
  the archive copies together. An agent that any copy holds is not a ghost.

### The call in the parent session

Some calls show as an **agent block**. Show Tools hides and shows it, like
any tool call. These calls have one:

- every `Agent`, `Task`, and `Workflow` call;
- a `SendMessage` call to an agent of this session;
- a Codex `spawn_agent` call whose thread Explorer found;
- an Antigravity `invoke_subagent` call whose conversation Explorer found.
  Its type is the call's `TypeName`, and its description the call's `Role`.
  Its outcome is "completed" when the child sent a report to its parent
  (a `send_message` in the child's step log, or the report in the parent's
  message files). Otherwise it is "launched; completion not observed": the
  files do not say when the child ends.

The block:

- **Header:** "Agent · <type> · <description> · <N> tools · <time> · <tokens>
  tokens · <outcome>". `SendMessage` and `Workflow` have a short header.
  - An unknown counter is "—", never 0.
  - An asynchronous call with no completion evidence says "launched;
    completion not observed", never "running".
  - An `isFork` agent has a "forked" badge.
- **Body:** open by default. It shows the prompt as Markdown. "Raw input"
  unfolds the JSON. "Result" unfolds the agent's final report, when the files
  hold it.
- **Actions:**
  - "Open agent" opens the agent's page. A Codex agent opens its thread, and
    an Antigravity agent its conversation.
  - "Show steps" loads one page of the agent's calls. It sends no request
    before the click.
  - On a `Workflow` call, "Show in Activity" opens the Subagents tab with the
    run in focus.
  - A call with no verified target has no action.
- **A ghost:** "Transcript not on disk" shows under the header, and the
  recorded outcome stays. "Show steps" shows its old progress steps, or
  "Steps unavailable".
- **The launch result:** "Async agent launched" is one line that unfolds.
- **The "Subagent finished" card:** a task notification of a known agent
  shows as a card with the status, the summary, the usage, "Open agent", and
  "Raw". Any other notification stays a folded notice (§17).

### The agent page

`/conversations/<session>/agents/<agent>` shows the transcript in the
Conversation Pane.

- **Ways in:** an agent block, a "Subagent finished" card, the "Subagents:"
  row in the session's Details (one link per agent; only a session with an
  agent has it), a node of the Subagents
  tab, a search hit, a bookmark, or the URL.
- **Breadcrumb:** above the title, one link per level from the session to the
  open agent ("Session › Agent A › Agent B").
  - A level opens its transcript at the call of the level below. A workflow
    level ("Workflow: <name>") opens the Subagents tab with the run in focus.
  - Until the graph answers, it reads "Session › <description or id>".
  - A Codex subagent thread and an Antigravity subagent conversation have
    the same breadcrumb, on their own page.
- **A link to a call** has `?tool=<toolUseId>`. The call shows expanded,
  highlighted, and scrolled into view. It shows also with Show Tools off, as
  long as the URL names it.
- **Title:** the description from the agent's `.meta.json`, else "Agent
  <id>". An internal run's title is its kind: "Compaction" or "Side question".
- **Under the title:** the latest outcome, the usage totals, and "<k> of <n>
  invocations report usage". An agent that was called more than once has one
  line per call, which opens the call. A ghost says "Transcript not on disk".
- **Details:** an "Agent ID:" row. "Show in Activity" in that row opens the
  Subagents tab with the agent in focus. The "Session ID:" row of a session,
  the "Thread ID:" row of a Codex thread, and the "Conversation ID:" row of
  an Antigravity conversation have the same link; on a Codex or Antigravity
  child it focuses the child. A Claude Desktop conversation has none.
- **As for a session:** Show Tools, Show Code Mode, Show Compactions, Copy as
  Markdown, and the Markdown, bundle, and PDF exports. The export's file name
  holds the agent id.
- **Bookmarks:** a bookmark made here holds the agent id, and opens this page
  (§15).
- **Forks and continuations** are sessions, not agents. Their links are in
  the Details (§16, "History links").

### Subagent badge on list rows

- A row whose subagent count is above 0 has a badge: a robot icon and the
  count, with the tooltip "Show <N> subagents in Activity". It is at the right
  end of the row's id line, so the chips never push it out of the sidebar.
- The count includes workflow agents, and no internal runs or ghosts. A Codex
  row counts all the threads under it, and an Antigravity row all the
  conversations under it, at every depth.
- A count of 0 or an unknown count has no badge. The count of a Cowork
  session is unknown.
- The badge is a link to `/activity?tab=subagents&center=<uuid>` with the list
  parameters, so a new-tab click works. It does not select the row. A click on
  the row, and Enter, still open the conversation.

### Search and MCP

- **Search:** each agent transcript is its own result, under its session's
  name, with the agent's description (or id) on the card. A click or Cmd+G
  opens the agent's page at the message. A Codex agent is a result like any
  thread, and an Antigravity agent like any conversation.
  - The scope pin, the bookmarks scope, the active filter, the project, and
    the source apply to an agent through its session.
  - Show Tools, Show Code Mode, and Show Compactions apply as for a session.
  - An agent's description gives no title hit.
  - The result of a Cowork session holds the session's own messages only.
- **Internal runs:** search and MCP cover them only while "Include internal
  runs in search and MCP" is on (§10).
- **MCP:** a `list_sessions` hit inside an agent carries `agent_id`.
  `get_session_outline`, `get_messages`, and `export_session` take it.

### Code

- Backend: `backend/cc_subagents.py` (which files belong to a session),
  `backend/cc_subagent_graph.py` (the links), `backend/cc_subagent_enrich.py`
  (the blocks and the cards), `backend/cowork_subagents.py`,
  `backend/codex/subagents.py`, `backend/antigravity/subagents.py`, and the
  routes in
  `backend/routers/conversations.py`.
  [docs/development/subagents.md](./docs/development/subagents.md) has the
  file layouts and the rules.
- Frontend: `frontend/src/components/message/blocks/AgentToolBlock.tsx`,
  `NoticeRow.tsx`, `frontend/src/components/subagents/AgentBreadcrumb.tsx`,
  `AgentInvocations.tsx`, and
  `frontend/src/components/conversation/SubagentLinks.tsx`.

---

## 20. Messages between sessions (issue #91)

Sessions can message each other: Claude Code with `SendMessage`, and Codex
agents within one thread tree. When you read one side of an exchange, the
other side is one click away, and a message that arrived during a turn shows
where it arrived.

- **A received message** shows as a row: "Message from @<name>" and the body.
  - The envelope does not show: no prefix line, no tags, no safety paragraph.
  - A message that arrived during a turn (a `queued_command` attachment)
    shows at its place in the turn, not at the end.
  - One row per message: a second copy with the same `msg_id` does not show.
  - The row shows also with Show Tools off. Its sender label in the exports
    and in MCP is "Message from @<name>".
  - A mode chip shows the sender's mode when it is not "prompting".
- **Links, both ways:** "From <title> →" on the received row, and "Sent to
  <title> →" on the send block (with Show Tools on). A link opens the other
  session at the message.
  - Claude Code links by `msg_id` only: the sender's result and the
    receiver's `origin` have the same id. Never by name, socket, or time.
  - "not in the archive": the other side is not in the archive.
  - No link and no such text: the search index cannot answer (no index, or
    the cloud-sync gate is closed).
- **"Sent because of: <first line>"** on a received row: the sender's prompt
  that led to the send (the nearest earlier prompt or received message in the
  sender's session). It opens the sender's session at that prompt.
- **Idle notice** (`notify_when_idle`): the row keeps its text, links to
  your own request in this session ("Your request →"), and to the peer.
- **Codex agent messages** show as `agent_message` tool calls, with the
  payload as the output. An encrypted payload shows "[Encrypted agent
  message]"; the ciphertext never shows.
  - Exact link: the sender's `spawn_agent` or `send_message` call with the
    same payload, within one thread tree.
  - Else a link to the sender's thread only (for example a worker's final
    answer to the root).
  - A worker's copy of its parent's turns is never a link target.
- **Antigravity messages (#170):** a `send_message` call, and the task of an
  `invoke_subagent` call, are messages to another conversation. The receiver
  gets each one as a `SYSTEM_MESSAGE` step, and Antigravity also keeps it in
  the receiver's `messages/<id>.json` (the archive copies both).
  - A received message shows as a received row: "Message from @<name>" and
    the body, without the system-message wrapper. The name is the sender's
    title from the message file ("Seed Counter (self)"), else the sender's
    conversation id.
  - Exact link: the same sender, receiver, and text. The send block says
    "Sent to <title> →". The `invoke_subagent` call stays an agent block
    (§19), and its task still links to the child's received row.
  - A message that only the message files hold shows at its time. The same
    message in a step and in a file shows once.
  - A message with `hideFromUser` (a notice from the system) stays a folded
    "System message" row, with no link.
- **Details: "Messages with:"** lists the other sessions, in the order of the
  first message. A session in the archive is a link; another shows its name.
- **MCP:** `get_messages` gives `peer_ref` on each such message (and on the
  tool call, with `include_tool_calls`); follow it with `get_messages`.
- **"Open in Messages tab"** after the row opens the Activity page centered
  on this session (§23).
- **Not yet:** the link across machines (`bridge-session`).
- Code: `backend/cc_peer_messages.py`, the `peer_messages` table in
  `backend/search_index.py`, the join in `backend/store.py`,
  `frontend/src/components/message/PeerMessageRow.tsx`,
  `frontend/src/components/conversation/PeerSessionsRow.tsx`.

## 21. Machines: one archive across machines (issue #92)

You can work on two machines, for example a work laptop and a personal Mac,
and see both machines' sessions in one archive. You choose exactly what
leaves each machine. Nothing leaves a machine by default.

- **Open it:** the "Machines" button (laptop icon) in the sidebar footer
  opens the Machines settings.
- **Machine identity:** each machine has a random id in
  `~/.claude-explorer/machine.json`, never the host name. Each machine writes
  only its own folder, `machines/<id>/`.
  - The first archive copy, also one that an MCP call starts, creates this
    machine's id.
- **Labels:**
  - "This machine's label" sets the own label (at most 64 characters, no
    control characters). The label travels with bundles and the shared folder.
  - The pencil on another machine's row sets a local name. It stays in
    `~/.claude-explorer/machine-labels.json` and never leaves this machine.
  - The shown label: the local name, else the machine's own label, else
    "Machine <first 8 characters of the id>".
  - While the cloud-sync gate of the data folder is closed, a new own label
    does not reach the archive copy of `machine.json` (HTTP 409).
    `claude-explorer machine label` refuses while the config is corrupt.
- **The machine chip:** the list row and the viewer header show the machine
  of a session, only when the archive holds two or more machines. Desktop
  conversations have no machine.
- **Export rules** (`~/.claude-explorer/export-rules.json`):
  - Mode: "Off (nothing leaves this machine)" (the default), "Export", or
    "Receive only". Receive only imports and pulls, and never sends.
  - Allow: one rule per line, a source (`claude-code`, `cowork`, `codex`,
    `antigravity`, or `*`) and a project glob. `~` expands; `*` stays inside
    one folder; `**` crosses folders.
    - The dialog's source names come from the source registry: each source
      with a machine folder (`machine_folder` in `sources.generated.json`)
      gives one name, in registry order. Desktop conversations have none.
  - Deny: one project glob per line. A deny always wins, and it fails closed:
    - A glob with no wildcard covers the folder and everything in it. A
      trailing `/` changes nothing.
    - A deny also matches through symbolic links, in both directions.
    - With any deny rule, a session with no project folder stays on this
      machine.
    - For a Cowork session, the deny rules check the folders that you picked
      for it (not its sandbox folder). With any deny rule, a Cowork session
      with no such folder stays on this machine.
    - For an Antigravity conversation, the project is its first workspace
      folder, and the deny rules check every workspace folder. With any deny
      rule, a conversation with no workspace folder stays on this machine.
  - Since: only sessions whose last record is on or after this day.
  - A whole session goes: its main file, its agent files, and their
    descriptions; for Cowork, the audit file and the sidecar. Desktop
    conversations and remote Cowork tasks never go.
  - A whole Antigravity conversation goes: its conversation file
    (`conversations/<id>.json`), its step log (`transcripts/<id>.jsonl`)
    with its older copies (`<id>.rev-<n>.jsonl`), and its subagent and
    message files (`subagents/<id>/`, `messages/<id>/`, `read.json` too).
    So the other machine shows the steps that only an older copy holds.
  - A conversation that Explorer cannot read also goes: its kept file
    (`raw/<id>.pb`) and its conversation file. The other machine shows it as
    a row with the machine chip and the same notice. With no summary time,
    the row shows the time of the sending machine's file.
    - With no workspace folder, any deny rule keeps it on this machine.
      With no summary time, "Since" checks the time of its `.pb` file.
    - A changed `.pb` goes again whole. The other machine keeps the old
      bytes as `.sync/raw/<id>.rev-<n>.pb`, and an older bundle never
      replaces a newer copy.
    - A `.pb` over 128 MiB (`MAX_RAW_BYTES`) stays, with a warning; the
      rest of the bundle still imports.
  - These stay on this machine:
    - the copy state (`<id>.meta.json`): it holds the absolute path of the
      Antigravity home, with your user name;
    - the brain artifacts (`artifacts/<id>/`): no view shows them yet.
  - No file that goes holds the path of the Antigravity home, except what
    Antigravity itself wrote into a conversation's steps (for example the
    log path in a subagent's start message), as in a Claude Code or Codex
    session. The workspace folders go, so the other machine can group by
    project.
  - The other machine keeps its own copy state and older copies of these
    files apart, in `machines/<id>/antigravity/<home_key>/.sync/`, so they
    never mix with the files that came from the sending machine.
- **Preview:** the list of files and the total ("N files, M") that the next
  export carries. It equals what the export writes.
- **Bundles:**
  - "Export bundle" downloads a `.cebundle` file. A passphrase encrypts it
    (AES-GCM); an empty passphrase means no encryption. The button is
    disabled unless the mode is "Export".
  - Each export carries only the bytes that are new since the last export.
  - "Import bundle" adds the files under `machines/<its id>/`, append-only.
    A file that diverged (also a `.json` file) keeps the old copy as a
    revision. A bad hash, a wrong passphrase, a passphrase for a bundle that
    is not encrypted, or this machine's own bundle refuses the whole import,
    and nothing is written.
  - Size limits refuse a whole bundle, with a reason that names the limit:
    `manifest.json` and `machine.json` at most 1 MiB, a `.json` file at most
    8 MiB, a session file at most 1 GiB, and all files at most 4 GiB and less
    than the free space of the data folder minus 1 GiB. An upload over 4 GiB
    gets HTTP 413.
  - A new encrypted bundle uses stronger key settings (scrypt N = 2^17).
    Bundles from before still import. A bundle that asks for key settings out
    of range (N from 2^15 to 2^18, r from 1 to 8, p from 1 to 16, and
    N < 2^(16·r)) is refused before any key work starts. An incremental part without its earlier bundle
    is skipped with a "missing_base" warning.
- **Shared sync folder:**
  - Set an absolute folder outside the data folder (for example in Dropbox).
    A `shared_archive_dir` in `config.json` that breaks this rule is ignored.
  - No folder name in the path may end in a dot or a space, on every
    platform: the settings page refuses it (HTTP 422), and `config.json`
    ignores it. Windows drops such a dot in `C:\data.` but keeps it in the
    `\\?\` form, so the check of "outside the data folder" could miss it.
  - The copy never follows a symbolic link in the shared folder, and copies
    only files inside it. A file over a size limit is skipped with a warning;
    the pass goes on.
  - The watcher writes this machine's allowed files to
    `<shared>/machines/<own id>/` (mode "Export" only), and copies every other
    machine's folder into this archive (every mode). The search index never
    goes there.
  - When a cloud client syncs the folder, Claude Explorer writes nothing there
    until you click "Allow writes in this <provider> folder". The copy from
    the other machines still runs.
  - The push writes only complete lines. The pull copies a file only when it
    equals its entry in the machine's signed list (see "Signed data and
    pairing"), so a file that the cloud client is still delivering waits for
    a later pass.
  - "Remove this machine's folder" (with a confirmation) deletes only
    `<shared>/machines/<own id>/`. What other machines copied stays with them.
    It removes nothing when that folder is a symbolic link, is outside the
    shared folder, or is inside the data folder.
    With the mode still "Export", the next pass sends the files again.
- **Signed data and pairing (D2):** without a signature, a bundle or anyone
  who can write the shared folder could claim the id of another of your
  machines and change what Explorer shows for it. So every machine signs
  what it sends, and Explorer refuses unsigned data.
  - **The key:** each machine has its own signing key in
    `~/.claude-explorer/machine-key.pem` (mode 0600). Explorer makes it on
    first need: the first export, the first push, or the first time the
    Machines dialog opens. The key never goes into the data folder, a
    bundle, the shared folder, a log, the API, or MCP. If the file is lost,
    Explorer makes a new key, and the other machines see a key change.
  - **The fingerprint:** 16 groups of 4 hex characters, for example
    `3f2a-…-91c0`. The Machines dialog shows this machine's fingerprint, and
    `claude-explorer machine fingerprint` prints it.
  - **Bundles:** each export signs the bundle. An import refuses, before it
    writes anything: a bundle with no valid signature ("This bundle has no
    valid signature. Claude Explorer imports only signed bundles."), a bundle
    changed after the export (the signature does not match), and a bundle
    with a key that the rule below refuses. The result shows the
    fingerprint of the key that signed it.
  - **Shared folder:** each push writes one file, `signed-manifest.json`. It
    holds the list of every file of the machine's folder (with its size and
    SHA-256) and the signature of that list, so a sync client can never
    deliver the list without its signature. A pull copies nothing from a
    folder with no signed list, a bad signature, or a list for another
    machine, and gives one warning. It copies a file only when its bytes
    equal the list. A file that differs waits: no warning on the first pass,
    one warning when it still differs on the next pass. A file that the list
    does not name is never copied. A file that leaves the list stays in the
    archive. Explorer hashes a file again only when its size or modified time
    changed.
  - **What a push signs:** only the bytes that this machine copied from its
    own session files, hashed from those files, never from the shared folder.
    When the shared copy of a file does not hold those bytes (someone changed
    it during the push), the file is left out of the signed list, with a
    warning, and the next push writes it again.
  - **Size:** the signed list may be at most 16 MiB (about 100,000 files).
    A push whose list would be bigger writes no new list, keeps the old one,
    and gives a warning that names `MAX_SIGNED_LIST_BYTES`.
  - **No rollback:** someone who can write the shared folder could put back
    an older signed list with its older files, or you could import an older
    bundle again. Each signed list and each bundle carries the time that the
    sending machine made it. Explorer only compares that time with earlier
    times from the same machine, so a wrong clock on one machine affects
    only that machine's own data.
    - **A time from the future:** data whose time is more than 24 hours after
      this machine's clock is refused, so that a false time cannot shut out
      the real machine's later data. The shared folder copies nothing, with
      this warning: "The shared folder holds data from <label> with a time
      more than 24 hours after this machine's clock. Explorer skipped it." A
      bundle import is refused ("This bundle was made more than 24 hours
      after this machine's time: its clock is wrong, or someone else made
      it."), and nothing is written.
    - **Older data with another key** (older than the newest data of the
      recorded key) still comes in, so a false time from another key cannot
      shut out the real machine. It never changes the recorded key and gives
      no key-change warning. Its session lines append, and a `.json` file
      that differs goes into a revision file; the archive keeps its copy.
    - **Pairing** (or an accepted key change) forgets the times of the other
      keys.
    - **Shared folder:** a list older than the last one that Explorer
      accepted from that machine with the same key copies nothing, with this warning: "The
      shared folder holds older data from <label> than this archive already
      has. Explorer skipped it." The same list again is accepted.
    - **Bundles:** an older bundle than the newest one imported from that
      machine still adds its session lines (append-only). Its `.json` files
      (for example a session title or a Cowork sidecar) never replace the
      archive's newer copies: they go into revision files, and the import
      result says how many. Its label does not replace the newer one either.
    - **Every `.json` copy keeps its history:** when a bundle or the shared
      folder replaces a `.json` file, the old bytes go into a revision file
      first.
    - **A bundle is read once:** the import copies an unencrypted bundle into
      its temp folder first, and checks and adds only that copy.
  - **The first signed data** from a machine records its key, in
    `~/.claude-explorer/machine-keys.json` (local to this machine).
  - **Another key** later, with "Require this key" off: Explorer accepts the
    data with this warning (in the import result, in the shared-folder pass,
    and in the Machines dialog until you pair again): "The signing key of
    <label> changed (old <fp>, new <fp>). If you did not reinstall Explorer
    on that machine, someone else may have sent this data."
  - **Another key** with "Require this key" on: Explorer refuses the data and
    shows the refused fingerprint in the Machines dialog.
  - **This machine's own id** in incoming data is refused, whatever the key.
  - **Pairing** (the Machines dialog, one row per other machine):
    - The row shows this machine's fingerprint and the other machine's key,
      with "Compare these with the Machines dialog on <label>. They must
      match."
    - The checkbox "Require this key for <label>" is off by default, with this
      warning: "When this is on, Explorer refuses data from <label> that has
      another key. If you reinstall Explorer on <label>, or its key file is
      lost, pair again here before its data can come in."
    - "Pair" saves the checkbox. When the row shows a changed or refused key,
      "Pair" accepts the key that the row shows and clears the warning.
    - The server pairs only the fingerprint that the row showed (HTTP 409 for
      another), so a dialog that is out of date cannot pair a key that you
      did not see.
    - A machine with no signed data yet shows "No signed data yet", and no
      pairing controls.
    - CLI: `claude-explorer machine trust <id> --fingerprint <fp>
      [--require | --no-require]`.
- **One session on two machines:** one row.
  - This machine's copy (live, or in its own archive folder) always shows.
  - Among the copies of other machines: when one copy is a prefix of the
    other, the longer copy shows; when they diverged, the copy of the lowest
    machine id shows.
  - The chip's tooltip names every machine whose copy is a prefix of the
    shown one. All copies stay on disk unchanged.
- **Codex:** this machine's Codex copy stays in `codex/<home_key>/`. Another
  machine's Codex goes to `machines/<id>/codex/<home_key>/`, so two machines
  with the same Codex home path never share a folder.
- **Antigravity:** the same rule. This machine's copy stays in
  `antigravity/<home_key>/`; another machine's goes to
  `machines/<id>/antigravity/<home_key>/`.
  - Only this machine's own copy leaves it, never a copy that it got from
    another machine.
  - On the other machine, the conversations show in the list, the viewer,
    and search, with the machine chip. When both machines hold one
    conversation, this machine's copy shows.
- **Search** finds words in imported and pulled sessions.
- **MCP:** `list_sessions(machine=...)` matches the machine id or the shown
  label (exact, case-insensitive). Each session gives `machine_id` and
  `machine_label`.
- **Not yet:** links across machines (`bridge-session`). They wait for the
  recorded cross-machine test (TESTING.md §11).
- Code: `backend/machines.py`, `backend/machine_keys.py` (the key and the
  trust rule), `backend/routers/machines.py`, the duplicate
  rule `pick_copies` in `backend/archive_sync.py`,
  `frontend/src/components/settings/MachinesSettings.tsx`.

### Remote images in sessions from other machines

A remote image loads when you view the session, so its server learns that
someone opened the session, and when. In a session from your own machine,
you (or your agent) put the image there. A session from another machine comes
from a bundle or the shared folder, and whoever wrote it can put a tracking
image there.

- **Remote image:** an `http` or `https` URL whose origin is not this
  server's. `data:` URLs, relative URLs, and this server's own routes (for
  example `/api/cc-image?...`) are not remote.
- **Session from another machine:** its `machine_id` is set and differs from
  `this_machine_id` of `GET /api/machines`. A conversation with no
  `machine_id` (Desktop, remote Cowork tasks, an archive with one machine) is
  from this machine. Until `GET /api/machines` answers, a session with a
  `machine_id` counts as from another machine (fails closed).
- **The setting:** Settings → Remote Images → "Load remote images in sessions
  from other machines". Default off. It persists in
  `~/.claude-explorer/preferences.json` (key
  `loadRemoteImagesFromOtherMachines`).
- **Sessions from this machine:** remote images load. The setting has no
  effect.
- **Sessions from another machine, setting off:** no remote image goes into
  the page. Each one shows a placeholder "Remote image not loaded (`<host>`)"
  (the host name only) with a link "Open in a new tab" (`target="_blank"`,
  `rel="noopener noreferrer"`, only for `http` and `https`).
- **Sessions from another machine, setting on:** remote images load with
  `referrerPolicy="no-referrer"`.
- **Every image follows the rule, with no exception:** image blocks, Desktop
  attachments, Markdown images (messages, compaction summaries), Code Mode
  media in the bubble and the overlay, and the image lightbox. Its Download
  and "Open original" buttons still work, because you ask for the URL then.
- **Agent transcripts** have the machine of their session: the backend gives
  an agent file the `machines/<id>` folder of the session's copy.
- **Never an image:** a source with another scheme (for example
  `javascript:`) renders no `<img>` and no link.
- **Exports and MCP:** no change. The PDF export already refuses every
  http(s) image; the Markdown exports keep the URL as text.
- Code: `frontend/src/components/message/remoteImages.ts` (the rule),
  `frontend/src/components/message/SessionImage.tsx` (the placeholder and the
  `<img>`). `ConversationPage` computes one mode per view and passes it down
  as a prop.

---

## 22. Tickets (issue #93)

You start sessions on one ticket in many ways: in a terminal, in an editor,
in the Desktop app, on another machine. The ticket page goes from the ticket
to every session and every turn that worked on it, and the PRs that came
out. Explorer reads only the transcripts. It calls no GitHub, Linear, or
Jira API and assumes no launcher.

- **References:** `backend/tickets.py` finds them in the drift pass.
  - `owner/repo#84`, and the URLs `github.com/owner/repo/issues/84`,
    `.../pull/84`, and `app.graphite.dev/github/pr/owner/repo/84`, in the
    title and in the text of user and assistant messages. Tool calls, tool
    output, and thinking do not count.
  - A bare `#84` needs a boundary: `(#84)` and `PR #84,` count;
    `abc#84`, `#84a`, `#0`, and `# Heading` do not.
  - A bare `#84` in message text counts only when the session's repo is
    known (see below). In a title or a branch it always counts; with no repo,
    it is the ticket "#84 (unknown repo)". The index keeps the other refs, so
    a later PR in the same folder makes them count.
  - Linear and Jira keys such as `ENG-123`: see "Linear and Jira".
  - The git branch: a path segment that starts with digits and then "-" or
    the end (`fix/84-search-tools`, `fix/84`).
  - Claude Code `pr-link` records: an exact link to a PR.
- **Limits:** at most 200 references per message and 2000 tickets per
  session; Explorer drops the rest in text order. The scan is linear, so a
  huge message cannot stall the index.
- **The ticket key** is `owner/repo#84` (lower case), `#84` when the repo
  is not known, or `ENG-123` for Linear and Jira. The same number in two
  repos is two tickets.
- **Linear and Jira** (`config.json`, no Settings UI yet). List the key
  prefixes in upper case; the default is empty, and then only URLs count:

  ```json
  {"ticket_keys": {"linear": ["ENG", "WEB"], "jira": ["OPS"]},
   "ticket_hosts": {"linear": "example-team", "jira": "example.atlassian.net"}}
  ```

  - `ENG-123` in text counts only when `ENG` is listed, with the
    boundaries of `#84`. `UTF-8` and `SHA-256` never count unless listed.
  - A branch counts when a segment holds a listed key in any case
    (`me/eng-123-fix-search`).
  - URLs always count: `linear.app/<workspace>/issue/ENG-123[/slug]` and
    `<site>.atlassian.net/browse/OPS-7`.
  - After a change to `ticket_keys`, restart Explorer: the index then reads
    every file again.
- **The repo of a bare #84** is the session's repo, found at query time:
  - a github.com Codex remote (`session_meta.git.repository_url`);
  - else the repo of the session's pr-link records, when there is one;
  - else the one repo that other sessions in the same project folder have;
  - else "unknown repo". Explorer never reads `.git/config`.
- **The ticket page** `/tickets/<owner>/<repo>/<n>` (`/tickets/_/_/<n>` for
  the unknown repo), or `/tickets/key/ENG-123`:
  - the heading `owner/repo#84`, `#84 (unknown repo)`, or `ENG-123`;
  - "Open in Linear (acme)" or "Open in Jira (acme.atlassian.net)". Explorer
    builds the link from a host; it never copies a URL from a message:
    - the host in `config.json` `"ticket_hosts"` (a Jira host, a Linear
      workspace), when it is set;
    - else the host that most references to the key name (a tie goes to the
      earliest reference);
    - else, for Linear, `linear.app/issue/ENG-123`; Jira has no link.
    - The system (Linear or Jira) comes from `ticket_keys` first, then from
      the chosen URL.
  - the PRs from the pr-link records of the listed sessions (open in a new
    tab). Only a `https://github.com/<owner>/<repo>/pull/<n>` URL shows;
    Explorer drops any other `prUrl`;
  - "Open in GitHub" next to a GitHub heading with a known repo: the issue
    URL `github.com/<owner>/<repo>/issues/<n>`, built from the page's own
    key (GitHub redirects it to the PR when the number is a PR). The
    unknown-repo page has no such link;
  - one row per session, newest first: the name (a link), the source, the
    entrypoint chip, the state and the machine when the archive has them,
    and the time in the format of the conversation header;
  - under each session, every message (turn) that names the ticket, and the
    title, branch, and PR references. A message reference opens the session
    at that message. When the title and a message have the same text (a
    session titled by its first message), the reference shows once, as the
    message, labeled "title and message".
  - "No sessions refer to this ticket." when there are none. "The ticket
    index is not ready yet." while the search index builds.
- **Details: "Tickets:"** in the conversation header links to each ticket
  that the session names in its title, a message, or its branch.
  **"PRs:"** links to each GitHub PR of the session's pr-link records (new
  tab). A PR that the session also names elsewhere shows in both rows.
- **The entrypoint chip** (list row and header) names the launcher: CLI,
  Desktop, VS Code, SDK, GitHub Action, Codex CLI, Codex exec, Codex VS
  Code. An unknown value shows as it is. The tooltip is the raw value.
- **Filters:** a named filter can match on Ticket or Entrypoint (see
  "Composable filters"). MCP: `list_sessions(ticket="owner/repo#84")`, or
  `ticket="ENG-123"` when the prefix is listed or a URL in the archive
  names it.
- **"Copy start command":** Settings → "Start a Session" holds an optional
  command template, empty by default. With a template, the ticket page shows
  the button. It fills the template and copies it to the clipboard. Explorer
  never runs it.
  - Placeholders: `{repo}`, `{issue}`, `{title}` (the newest session's
    name), `{cwd}` (the newest session's project folder).
  - `{repo}` and `{issue}` are checked (`owner/repo`, digits).
  - **Put `{title}` and `{cwd}` outside quotes.** Explorer fills each as
    one single-quoted shell word. Double quotes are not enough: interactive
    bash and zsh still run history expansion (`!#`) inside them.
    - When the template has `{title}` or `{cwd}` inside quotes, Settings
      shows "Put {title} and {cwd} outside quotes: Explorer quotes them.",
      and the ticket page shows no button.
  - **Only safe characters fill in.** Quotes alone do not stop every
    shell: cmd.exe does not treat `'` as a quote, and PowerShell ends a
    command at `;`. Explorer cannot know which shell the user pastes into,
    so one rule makes `{title}` and `{cwd}` inert in bash, zsh, cmd.exe,
    and PowerShell. Settings names the characters that Explorer keeps.
    - Safe characters: Unicode letters and digits, space, and
      `- _ . , : / # @ + =`. `{cwd}` also keeps `\` and `~`.
    - `{title}`: each other character (a newline too) becomes a space.
      Runs of spaces become one, and the ends are trimmed. A title that
      starts with `-` gets a leading space, so no program reads it as a
      flag. An empty result fills as `''`.
    - `{cwd}`: an absolute path (`/...` or a drive letter) of only safe
      characters fills unchanged. Any other value fills as `''`. Explorer
      never changes a path's characters, because a changed path names
      another folder.
  - Examples:
    - `claude --bg "Fix {repo}#{issue}: "{title}`
    - `claude --cloud "Fix {repo}#{issue}"`
    - `cd {cwd} && claude "Fix {repo}#{issue}: "{title}`
    - Herdr: the Herdr command that starts an agent in a folder, with
      `{cwd}` outside quotes (see the Herdr docs).
- **Not yet:** the Messages view scoped to a ticket (#91, the Messages tab);
  GitLab, custom patterns, and a Settings UI for `ticket_keys`.
- Code: `backend/tickets.py`, the `ticket_refs`, `ticket_prs`, and
  `ticket_sessions` tables in `backend/search_index.py`, the join in
  `backend/store.py`, `backend/routers/tickets.py`,
  `frontend/src/components/tickets/`.
## 23. Session state and the Activity page (issues #91 and #46)

You run many sessions at once, and most questions are about the ones that
still work: who talks to whom now, and what a session's workers do. The
state chip and the Activity page answer that without opening each session.

### Session state

| Chip | Rule |
|---|---|
| Running | Claude Code only: `~/.claude/sessions/<pid>.json` names the session, and the pid is alive. Local machine only, read in place. |
| Ended | A `cost-state` or `continued-in` record after the last turn (a resumed session appends after its old `cost-state`). |
| Open | No end record after the last turn, and the last activity is less than 7 days old. |
| Ended (no exit record) | No end record, and 7 days old or more (a crash, or a version before the end record). |

- Codex, Cowork, and Antigravity have no exit record: Open or Ended (no exit
  record) by age. An Antigravity conversation is Open while its last
  activity is less than 7 days old (#170).
- Desktop conversations have no state and no chip.
- A registry file counts when it starts with one complete JSON object; the
  bytes after the object are ignored (Claude Code can leave the tail of an
  older write). A file with no complete object at the start is skipped: its
  session falls back to the transcript rule.
- The chip shows on list rows and in the header. On a list row, "Ended (no
  exit record)" shows as "Ended (no exit)", with the full label as the
  tooltip, so the row keeps the model, date, and count on one line. MCP `list_sessions` gives
  `state` and takes `state` ("active" = running or open).
- Code: `backend/session_state.py` (a tail read of the transcript, cached by
  path, mtime, and size).

### The Activity page

`/activity` shows what your sessions and their workers do.

- **Ways in:** the "Activity" icon in the sidebar footer, the "Activity"
  button in the conversation toolbar, "Open in Messages tab" (§20), "Show in
  Activity" in the Details (§19), and the subagent badge (§19).
- **Tabs:** Messages, Code Mode, and Subagents.
- **The URL** holds the whole state, so Back, Forward, and reload restore it.

| Parameter | Meaning |
|---|---|
| `tab` | `messages`, `code_mode`, or `subagents`. With none, or an unknown value: Messages. |
| `center` | The session that the page is about. The sidebar link gives none. |
| `scope=list` | Subagents tab only: the sessions of the Conversation List, not one session. It removes `focus`. |
| `focus` | Subagents tab only: the agent, run, or conversation in focus. |
| `project` or `path`, `q`, `title`, `filterMode`, `pin` | The Conversation List's parameters. Every link to the page keeps them. From `/projects/<slug>`, a link adds `project=<slug>`. |

- A change of the tab, the scope, or the focus adds a history entry. A change
  to another tab drops `scope` and `focus`.
- **The toolbar button:** on a session it opens the tab that you used last on
  this page (kept in the preferences; Messages the first time). On an agent's
  page it opens the Subagents tab with the agent in focus. A link with `tab=`
  opens that tab.
- Code: `frontend/src/lib/activityUrl.ts` (the URL),
  `frontend/src/components/messages/ActivityPage.tsx`.

### Messages tab

- **Scope:** "All active sessions" (the default: every Running or Open
  session, and the messages between them), or "Around this session" (only
  with a center): the sessions k hops away in both directions, k = 1 to 5 or
  "all". k is 2 when you pick the scope.
- **Views:**
  - **Sequence:** one lane per session, time goes down, one arrow per message.
    - The view is one scroll box, sideways and down; the lane heads stay at
      its top. An arrow to "N other sessions" goes to that lane like any other.
    - An arrow's label starts 8 px from the sender's lifeline, on the arrow's
      side, so it shows whenever the sender's lane does. A label that fits the
      room up to the next lifeline (at least 160 px), measured in its real
      font, shows in full; a longer one is cut with "…" to fit. The full text
      is the tooltip and the accessible name.
    - A lane head gives the name its whole first line, with the full name as
      the tooltip; the state chip and "…" are on the second line.
  - **Graph:** one node per lane, and one node per folded group ("+N
    sessions"; a click expands it, as in Sequence). One edge per pair of
    nodes: "3 ⇄ 1" when both directions exist (the first number from the
    upper node), else the count and an arrow: "2 ↓" (upper to lower) or
    "2 ↑" (lower to upper) (@dagrejs/dagre).
    - "Fit" (and the first render) fits the pane width and height, but stays
      between 75 % (`GRAPH_MIN_SCALE`) and 100 %, so labels stay readable
      (12 px nodes, 11 px edges at 100 %). Below 75 % the pane scrolls both
      ways. "+" and "−" zoom from 25 % to 200 %; a drag scrolls.
  - **List:** one row per message: from, to, time, text.
- **A click** on an arrow, a row, or an edge opens the message in the session
  that is not the center (no center: the receiver). A session that is not in
  the archive has no link; its tooltip says "not in the archive".
- **Order:** depth first by the derived hierarchy, labeled "Order: derived
  (parent = sender of the first message)". The first message is by the
  session's own record times.
  - Siblings: the earlier first message (sent or received) first. Sessions
    with no message in scope come after them, newest last activity first.
  - Pinned lanes come first, in pin order.
- **Folding:** around a session, a session 2 or more hops away folds under the
  hop-1 lane that reaches it ("+N sessions"). A click expands it.
- **Lane menu ("…"):** Pin or Unpin, Hide, Collapse or Expand (the derived
  subtree). A collapsed lane shows "+N sessions" (N = its hidden subtree); a
  click on it expands the lane. "Hidden: N" shows the hidden sessions again.
- **Subagents:** with "Subagent edges" on, every agent transcript of a session
  in scope is a session of its own, also one that sent no message.
- **Text of a message whose receiver is not in the archive:** the
  `SendMessage` input, read from the sender's own transcript.
- **Lane limit:** 12 lanes; the rest share the lane "N other sessions". A pick
  in its list pins that session.
- **Filter:** the tab has its own named filter ("No filter" by default),
  separate from the sidebar's active filter. The filter targets of §"Composable
  filters" apply, also "Message text" (the messages of the session) and
  "Active within" (a duration such as 12h or 7d).
- **No exceptions:** a filter that removes the center removes it, and the tab
  says "The active filter hides this session." Other empty states: "No active
  sessions." and "No sessions match the filter."
- **Subagent edges** (a toggle): agent transcripts show as their own sessions,
  with an edge to their main session. Off: an agent's messages count for its
  main session.
- **Saved per center session** (one set without a center): view, scope, k,
  subagent edges, filter, folds, pins, and hides.
- **Data:** `GET /api/peers/active` and `GET /api/conversations/{uuid}/peers?hops=&subagents=`
  (`backend/store.py:peer_graph`). Time and text come from the search index.
- Code: `frontend/src/components/messages/`.

### Code Mode tab

The Code Mode runs of the center session, each with its data-flow diagram
(§18). A click opens the run in the conversation. Without a center: "Pick a
session to see its Code Mode runs."

### Subagents tab

The subagents of one session, or of the sessions in the Conversation List, as
a **Tree** or a **Graph**. It shows Claude Code, Codex, Cowork, and Antigravity
sessions.

#### Scope: one session or the list

- The switch "This session" / "This list" is the first control.
- **"This session"** shows the center session. Without a center it is
  disabled, with the tooltip "Open a conversation to see its session".
- **"This list"** shows the sessions of the Conversation List ("List scope",
  below). It keeps the center and drops `focus`. Without a center, the tab
  shows this scope.
- The switch works also while a session loads, or when it cannot load.

#### What the tree holds

"Session" is at the top. Each node is under the one that it came from:

| Node | Its place |
|---|---|
| Agent | Under the agent or the session that called it |
| Workflow agent | Under "Workflow: <name>", which is under its caller |
| Fork, Continued | Under the conversation it came from. Each has its own icon |
| Codex review, guardian-review, or memory-consolidation thread | Under its parent thread |
| Antigravity subagent conversation | Under the conversation that started it |
| Compaction, Side question | In the group "Internal runs (N)" |

- **A row** shows the kind, the type, and the description or title. An
  agent's row also shows its usage and its latest outcome.
  - An unknown counter is "—". "<k> of <n> invocations report usage" shows
    when some calls report none.
  - "launched; completion not observed" is never "running".
  - A ghost adds "Transcript not on disk".
- **"Internal runs (N)"** is folded, unless the session has only internal
  runs. The toggle in §10 does not change this group.
- **"Unlinked"** holds the agents and the runs whose call Explorer cannot
  name for sure. It is not an error. Three things put an agent there:
  - Its files do not name the call, or two calls fit.
  - It comes from an older Claude Code, which does not name the parent of a
    nested agent. The agent moves to its place when you open it, focus it, or
    open its caller.
  - Its place is impossible: two parents, itself as the parent, a cycle, or a
    parent that is no agent of this session. Its own children stay under it.
- **A nested agent sits under its caller** at once, whichever agents you
  opened before. Its outcome and usage show after Explorer read the caller's
  transcript: when you open the agent's page or focus it. This adds facts, and
  moves no row.
- **A Codex child thread** (or an Antigravity child conversation) as the
  center shows the tree of its root, with the child in focus. When you leave the focus, the root becomes the
  center in the URL. Back returns to the child.

#### Views and switches

- **"Tree" or "Graph":** the Graph for 50 agents or fewer, and the Tree for
  more, until you choose one.
- **"Subagents"** (on by default) shows the nodes. When the session has no
  node at all (no agent, internal run, fork, continuation, or workflow run),
  it is disabled, with the tooltip "This session has no subagents".
- **"Tool calls"** (off by default) shows the calls of one node, as described
  below.
- The preferences keep all three. The list scope keeps its own choice of view,
  and shares the two switches.
- **The switches win over the focus,** with no exception. With "Subagents"
  off, no node shows, the focused one included, and "Tool calls" shows the
  session's own calls. An `Agent` call is then a plain call. With both off:
  "Both layers are hidden".

#### Focus

- "Focus" on the selected node, or `focus=<id>` in the URL, makes that node
  the top of the tree. Its children start folded.
- A breadcrumb shows the levels above. A click on a level moves the focus.
  "Session" or Esc leaves it. "Show calls" turns on "Tool calls".
- When you leave the focus, the session's folds and selection come back, and
  in the Graph also its zoom and pan.
- A `focus` that names no node shows "No subagent <id> in this session", and
  no tree.

#### Tool calls

- They are the calls of the top node only, never of its children: the
  session's, or the focused node's. A workflow run has none.
- "own calls" names the 3 most used tools with their counts ("Read (5)"),
  then "more".
- One page shows at a time, the last page first, from one request. "Earlier"
  and "Later" replace it.
- "No errors in inspected activity" shows when the page has no error. It says
  nothing about the other pages.

#### Tree keys

The keys work while the tree has the keyboard focus.

| Key | Action |
|---|---|
| Up, Down, `j`, `k`, Ctrl+n, Ctrl+p | Move |
| `g`, `G`, Home, End, Alt+<, Alt+> | First or last row |
| Right | Unfold |
| Left | Fold, or go to the parent |
| Enter | Open the agent's page or the conversation. A workflow run or a group folds or unfolds |
| Esc | Leave the focus |

#### Graph

The same nodes, groups, folds, focus, switches, and keys as the Tree, drawn as
boxes.

- **Zoom and pan:** "+", "−", and "Fit"; a drag pans. The pane fits the
  drawing when it first shows, when a node gets the focus, and when a fold or
  a switch changes its size. It does not fit when you leave the focus, or
  return to a node that was in focus: that view gets its zoom and pan back,
  until the next fold or switch.
- **Layout:** siblings stand from left to right in the Tree's order.
  "Unlinked" and an open "Internal runs (N)" are dashed frames. A fork (a
  dashed border) or a continuation is never in a frame.
- **Lines:** a solid line joins a caller and its agent. Dashed lines in their
  own colors show forks, continuations, and `SendMessage`. They move no node.
- **Nodes** are buttons, named by their kind, description, and outcome. A
  click or Enter opens the agent's page or the conversation. On a workflow run
  or a group, it folds or unfolds. The node under the pointer or the keyboard
  shows "Focus", "Expand" or "Collapse", and with "Tool calls" on, "Calls".
- **Tool calls** hang under their node from top to bottom, in recorded order.
  They stand left of its children. The calls of one batch stand side by side.
  A dashed line between calls means "recorded next". At most 200 show.
  - One node shows its calls at a time: the top node first. "Calls" on
    another node, or a new focus, moves them there.
  - Under the pane: the node's name, "own calls", the error line, and
    "Earlier" and "Later".
  - A call's box shows the tool, its short input (for an `Agent` call, the
    description), then the result and the time. A click opens the transcript
    at that call. The id of the agent is in the tooltip and the accessible
    name. The box shows it only when the call has no short input.

#### List scope

The sessions of the Conversation List: the rows that the sidebar's filters
show, in the same order, under the same folder headers. Rows in a collapsed
folder count too. The scope pin hides nothing here, as in the list.

- **No exception for the open conversation.** When the filters hide the
  center, it is no row. "This session is hidden by the Conversation List
  filters" says so.
- **Totals** cover the whole filtered list, from the list's own data: sessions,
  sessions with subagent transcripts, subagents, and internal runs.
  - An unknown count (Cowork) makes its sum "at least N". A Desktop chat
    counts 0.
  - When every count is 0: "No subagent transcripts or internal runs reported
    in these N sessions. Expand a session to inspect its activity."
- **Rows:** pages of 50 sessions ("Earlier", "Later"). A row shows the name,
  the two counts ("—" when unknown), and the last activity. A session with no
  subagents is a row too. The Tree draws rows, and the Graph draws one box per
  session. The rows are the default.
- **Expand:** a click opens one session and closes the one before. It shows
  that session's Tree or Graph, with the same switches and the same default
  for 50 agents.
  - Only the open session loads its graph. The scope itself loads none.
  - A session that leaves the page or the filters closes.
  - "Focus" opens the session scope, focused on the node.
- **Empty list:** the empty texts and the buttons of the Conversation List
  ("Clear active filter", "Show all projects", "Show older sessions").

#### When there is nothing to show

- **A Claude Desktop conversation:** "Activity is not available for this
  source". The page asks the server for no graph. It takes the source from the
  loaded Conversation List, else from the conversation itself.
- **A failed request:** "Could not load the subagents."

Code: `frontend/src/components/subagents/`. `SubagentsTab.tsx` (the session
scope), `ListActivityView.tsx` (the list scope), `agentTreeModel.ts` (the one
rule set for both views), `AgentTree.tsx`, `AgentGraph.tsx`,
`AgentGraphSteps.tsx`, `agentGraphModel.ts`, and `ActivityControls.tsx`. The
empty state is `ListEmptyState` in `ConversationList.tsx`.

---

## Cross-cutting rules

### Toasts

- Toasts use `sonner`'s `Toaster` mounted once at the App root.
- Position: **top-center**. This avoids being occluded by the
  SearchPanel (right-edge) or the sidebar.
- Loading toasts use `toast.loading(id)`; success / error transitions
  reuse the same `id` so one toast updates in place rather than stacking.
- Errors that the user can resolve themselves (auth, missing creds) get
  a **Details** action that opens the FetchDialog.
- Transient network errors (DNS, offline) are classified as transient
  and do NOT raise an error toast — the connection-status indicator
  handles them.

### Fetch / Refresh pipeline

- The header **Refresh** button (sidebar top-right, `RefreshCw` icon)
  triggers the full capture+fetch pipeline via SSE
  (`GET /api/fetch/refresh?incremental=true`). See `CLAUDE.md` →
  "Web UI Refresh button (Build-9)" for the SSE event schema.
- The button is disabled while a pipeline is running. A second concurrent
  request would receive HTTP 409; the disabled state is defense in depth.
- The Refresh icon spins (`animate-spin`) while running.
- The FetchDialog (Details modal) exposes manual **Full Refresh** and
  **Fetch New** actions that hit `/fetch/start` directly and do NOT
  auto-trigger capture.
- Only one fetch runs at a time. While a Refresh or a `/fetch/start` fetch
  runs, the server refuses a second one of either kind with HTTP 409. An
  `EventSource` cannot read that status, so the page asks
  `/fetch/status` (`fetch_in_progress`). The dialog or the toast then
  shows "Another fetch is already running. Wait for it to finish, then
  try again." instead of "Connection lost".
- While the Cowork tasks download, the toast shows "Cowork task 3/18:
  <title>". The Cowork step counts the tasks of each workspace from 1, so
  it does not continue the "Fetching N/M" count of the chat phase.
- Every fetch also archives the account's **remote Cowork tasks**:
  sessions that ran in Anthropic's cloud, listed in claude.ai under
  "Chats and tasks". `chat_conversations` does not list them, so an
  account that only runs tasks would otherwise fetch nothing. They appear
  under the **Claude Cowork** source filter, like local Cowork sessions.
  The `complete` message counts them ("Fetched 0 conversations and 18
  Cowork tasks across 2 workspace(s).").
- The count includes only the tasks that brought new messages. A task
  with only a new title gets the new title, but the count does not include
  it. An incremental fetch skips a task only when its `updated_at` and its
  `last_event_at` did not change.
- **A Cowork task that fails to download is never hidden.** The `complete`
  message then names up to three failed tasks ("2 Cowork tasks could not
  be downloaded (A, B). The next Refresh tries them again."), and the final
  toast is a **warning** with a **Details** button, shown for 15 seconds,
  instead of the green success toast.
- Incremental fetches re-download a conversation whose server
  `updated_at` is newer than the local copy, not only conversations
  missing from disk.
- **Every fetch first copies the local sources into the archive** (the
  Codex sessions, from slice 1 of the Codex plan; the Claude Code and local
  Cowork sessions, from #92). The copy runs before the capture, so it runs
  also without credentials.
  - Refresh copies for at most 20 s; the watcher copies the rest.
  - It waits up to 60 s for another writer (the watcher, the CLI, an MCP
    server). If the lock stays busy, the toast shows "Another Claude
    Explorer process is copying sessions into the archive. This
    fetch skipped the copy; the next one does it." (`phase: "codex"`), and
    the claude.ai fetch continues.
- **A Claude Code or local Cowork session stays in the list after Claude
  deletes its file.** The watcher, the backstop, and Refresh copy each
  session file (also the subagent files and the Cowork sidecar) into
  `<data folder>/machines/<machine id>/`. The copy only grows.
  - While the live file exists, the list, the viewer, search, and MCP show
    the live file. When it is gone, they show the archive copy, with no
    notice. MCP reads the copies, but does not copy.
  - The first copy writes about as much as `~/.claude/projects` holds (for
    example 5.8 GB). If the data folder is cloud-synced, the cloud-sync
    consent (below) also sends these sessions to that cloud service.
  - **Windows without long paths** (`LongPathsEnabled` = 0, the Windows
    default): a path has at most 259 characters. The copy's path is the
    original path plus about 58 characters, plus the length difference of
    the data folder and `~/.claude` (with the default folders, about 80 in
    all).
    - Claude Explorer opens every file under the archive with its
      extended-length form (`\\?\C:\...`, `\\?\UNC\server\share\...`). So
      each copy is written with its `.meta.json` record, whatever the
      setting is.
    - The list, the viewer, search, and MCP read such a copy after Claude
      Code deletes the original. They show its path in the normal form,
      without the `\\?\` prefix.
    - Before this rule, a copy longer than 259 characters was not written,
      and a copy of about 248 to 259 characters lost its `.meta.json`.
      Measured on the Windows ARM64 VM, 2026-11-28
      (`scripts/probe_long_paths.py`).
- **The cloud-sync gate refuses a fetch** (see "Cloud-sync gate" below).
  Refresh, **Fetch New**, **Full Refresh**, and **Re-download** get HTTP
  409 before any network call. The message names the folder and the
  provider.

### Cloud-sync gate

Work transcripts must not reach a cloud service by accident. So Explorer
writes nothing into a folder that a cloud client syncs, until the user
allows it (plan D13).

- **What counts as cloud-synced:** the data folder, the search index file,
  or `cc-images/` is under iCloud Drive, a Dropbox root, a OneDrive root, a
  Google Drive root, or `~/Library/CloudStorage/`. Symlinks are followed.
  When detection cannot decide, the folder counts as cloud-synced.
  - Detection is best effort: a sync client that is not in this list is
    not detected.
- **While the gate is closed:**
  - Refresh and the other fetch actions are refused (HTTP 409).
  - A settings change is not saved on the server (`PUT` and `PATCH
    /api/preferences` get HTTP 409). The page keeps it in the browser's
    local storage.
  - The archive copy of the local sources is skipped.
  - The search index and the list-summary cache write nothing. Search
    uses its linear-scan fallback, and the list reads each session.
  - Startup does not create the data folder or run the layout migration.
  - New Claude Code images go to `~/.claude-explorer/cc-images-pending/`
    (the `cc-images/` layout), and the viewer shows them from there. If
    that folder is cloud-synced too, they go to the platform cache folder.
    No image is skipped.
- **The cloud-sync gate banner:** while the gate is closed, a persistent
  banner (`CloudSyncGateBanner.tsx`) shows at the top of the app, below the
  corrupt-config banner. It reads `cloud_sync_gate` (`provider`, `folder`,
  `data_dir`) from `GET /api/config`, which is `null` while the gate is
  open. It names the provider and the folder. It has no
  close button, because the refused writes need an explanation. It shows
  also when the data was in a cloud folder before the upgrade. Its
  **Allow writes…** button opens the consent dialog.
- **The consent dialog** (`CloudSyncConsentDialog.tsx`) has three steps:
  1. A warning that names the provider and the folder. **Continue**.
  2. A check box: "I understand that <provider> uploads my conversation
     data to its cloud." **Continue** stays off until it is checked.
  3. A text field for the typed provider name. **Allow writes** stays
     off until the text matches the name (spaces at the ends and case do
     not matter).
  - **Cancel** at any step sends nothing. The dialog opens again at
    step 1.
  - An error (for example 409, when the folder or the provider changed)
    shows in the dialog, and the dialog stays open.
  - On success the dialog closes, the page reads `/api/config` again, and
    the banner goes away.
- **To allow the writes:** step 3 of the consent dialog calls
  `POST /api/write-consent/cloud-sync` with the folder and the provider
  that it showed. The route needs the header
  `X-Claude-Explorer-Action: allow-cloud-sync-writes` and a same-origin or
  loopback `Origin`. It writes `allow_writes_in_cloud_sync` (the resolved
  data folder) into `~/.claude-explorer/config.json`.
  - A moved data folder no longer matches the key, so the gate closes
    again.
- **After the opt-in:** the next watcher scan moves each pending image
  into `cc-images/` (copy, `fsync`, size check, then delete the pending
  copy).
- **To revoke:** delete the key. The data that is already there stays.

### Source badge and source filter

You read and filter sessions of several agents in one list, so each row
says which agent wrote it.

- **The badge:** the Conversation Pane header shows the source's short
  label from the registry (`sources.generated.json`), for example "Code",
  "Codex", or "Antigravity". A list row shows the source icon, and its
  tooltip is the source's label.
- **Antigravity (#170):** the badge and the row tooltip add the
  interface from `source_interface`: "Antigravity CLI" or
  "Antigravity desktop". With no value, they say "Antigravity".
  - The interface comes from the home's folder name: `antigravity-cli`
    gives "CLI"; `antigravity` and `antigravity-ide` give "desktop". A
    custom home with another folder name gives no value.
  - **On Windows, a desktop conversation says "Antigravity CLI".** There,
    the CLI and both desktop apps (Antigravity and Antigravity IDE) write
    into `%USERPROFILE%\.gemini\antigravity-cli`. The files give no way to
    tell them apart, so Explorer does not guess (#170 G9).
- **The source filter** lists "All Agents", then every source of the
  registry, in registry order, each with its icon: "Claude Desktop",
  "Claude Code", "Claude Cowork", "Codex", and "Antigravity". No
  component keeps its own list of sources.

### Which sessions the list shows

The user may want to see and search any session that had an effect on
their work (AGENTS.md, "Guiding Principles").

- The list shows every session that has a turn: a user message or an
  assistant message.
- A session with only an assistant turn shows too. Before 2026-11-14 the
  list hid a Claude Code or Cowork session that had no user message, but
  search still found the Claude Code one.
- The list hides only a session with no turns. Examples:
  - a 0-byte Claude Code file;
  - a file with only metadata rows;
  - a remote task that was opened but never got a prompt.
- The list, the viewer, and search agree: each one shows the same sessions.
- Claude Code and Cowork agents are never rows. A Codex subagent thread is a
  row of its own. A row can have a badge with the count of its subagents
  (§19, "Subagent badge on list rows").

### Emoji in titles

A title from the API can start with an emoji, for example "⚡ Weekly
report". In color, that emoji looked like one of the app's colored source
icons, so users did not read it as part of the title (issue #44).

- **Every emoji in a title renders in grayscale.** `TitleText`
  (`frontend/src/components/TitleText.tsx`) puts each emoji in a
  `span.title-emoji` with Tailwind's `grayscale` class.
- **The title text does not change.** Copy, export, search, and filters
  use the exact API title, emoji included.
- **A hover shows the exact title** on the list row and on the header.
- **Places that use `TitleText`:**
  - the Conversation List row;
  - the conversation header;
  - the search result card: the name line, and the snippet of a title match;
  - the pin chip and the "No matches … in <name>" line of the Search Pane;
  - the items of the pin menu.
- **A new place that shows a title MUST use `TitleText`.**
- **Places without the style:**
  - Message text, also a message snippet in the Search Pane. An emoji
    there is message content.
  - Exports (Markdown, PDF, MCP) and file names. They keep the exact
    title, and no app icon is near it.
  - Native tooltips, and the fetch progress text (toast and Fetch dialog).
    These are plain text, with no source icon beside the title.
- **Why not `font-variant-emoji: text`:** a test on macOS (2026-11-12)
  showed that it does not work.
  - Chromium 156 drew a text glyph only for ⚡.
  - WebKit (Playwright 27.2) does not support it.
  - Firefox 157 drew empty "missing glyph" boxes. After that, it also drew
    boxes for the same emoji in other elements of the page.
  - `filter: grayscale(1)` works in all three.
  - Do not add `font-variant-emoji` anywhere in the app.

### Conversation list dim states

In addition to the scope-pin dim (Section 5), the list dims rows for:

- **Phantom sessions** (empty Claude Code sessions): hidden by default,
  toggled by the "Empty" checkbox in the sidebar header.
- **Group-by-project** mode: only available when the source filter is
  "All Agents", "Claude Code", "Codex", or "Antigravity". See
  "Conversation List filters".

### Conversation List filters

The user often wants only the sessions that are active now, or only one
project. These controls hide the other rows. Spec and test cases:
[PLANS/2026.10.25-sidebar-list-filters.md](./PLANS/2026.10.25-sidebar-list-filters.md).

**No exceptions.** Each filter applies to every row. The open
conversation is hidden when a filter excludes it. The Conversation Pane
still shows it.

**The same rows on the Activity page.** The list scope of the Subagents tab
(§23, "List scope") shows the rows that these filters leave, in the list's
order and under its folder headers.

- A change of a filter changes both at once. This includes the typed search,
  which is not in the URL.
- A link to the Activity page keeps the list's URL parameters (§23, "The
  Activity page"), so the filter stays.
- The scope pin only dims rows (§5), so it hides nothing in either place.

**Filters and Sorting** (round 4 of the spec,
[PLANS/2026.10.26-sidebar-filters-accordion.md](./PLANS/2026.10.26-sidebar-filters-accordion.md)):
every control below the "Search titles and projects" field sits in one
section that opens and closes from its header.

- Closed by default. The per-user preference `sidebarFiltersOpen` keeps
  the user's choice across reloads and restarts.
- The header shows "N active" when N filters differ from their defaults:
  the active filter, the source, the workspace, a project or path
  filter, a time window other than Forever, "Empty", and "Archived". The
  sort and the grouping do not count, because they hide no rows.

**Recent sessions** (the "Last:" dropdown, a sidebar row below the sort
controls; round 2 of the spec,
[PLANS/2026.10.26-list-filter-dropdowns.md](./PLANS/2026.10.26-list-filter-dropdowns.md)):

- Windows: 8 hours, 1 day, 3 days, 1 week, 2 weeks, 1 month (30 days),
  3 months (90 days), 6 months (180 days), 1 year (365 days), and Forever,
  which turns the filter off. Default: Forever (since 2026-10-26), so a
  new user sees every session; a saved window does not change.
- The list hides each row whose `updated_at` is older than now minus the
  window. The list applies the cutoff again once a minute.
- Per-user preferences `listRecentOnly` (false for Forever) and
  `listRecentHours`. A saved number of hours that is not a window (from
  the old hours field) shows as its own option, such as "48 hours".

**What a project is** (Settings → Conversation List → "Projects are";
per-user preference `listProjectKey`; round 3 of the spec,
[PLANS/2026.10.26-list-project-key.md](./PLANS/2026.10.26-list-project-key.md)):

- **Folder path** (default): each folder is its own project. An entry's
  label is the last two folders of its path, with more folders when two
  labels would be the same, so `~/Source/clientco/ai` reads
  "clientco/ai". The full path is the entry's second line.
- **Folder name**: folders with the same last name are one project, as
  before. The second line is the path, or "N folders" when the name
  covers more than one.
- Paths inside the home folder show as `~/...`; `/api/config` reports the
  home folder as `home_dir`.

**Project or path** (per tab, in the URL):

- `?project=<name>` shows the rows whose `project_name` equals `<name>`,
  ignoring case. `project_name` is the last folder of `project_path`, so
  one project can hold several paths.
- `?path=<path>` shows the rows whose `project_path` equals `<path>`.
- Only one of the two is active. Rows without a project (Claude Desktop,
  Cowork) do not match either.
- **Sidebar project picker:** a button that opens a list with a field,
  "Type to filter projects". The list has "All projects" first (also
  while the user types), then the active filter when no entry stands for
  it (such as "ai (all folders)" for an old `?project=` link in path
  mode), and then the projects of the loaded list, newest first by their
  latest session. Typing keeps the entries whose label or path contains
  the text, ignoring case. The arrow keys and Enter pick an entry;
  Escape closes the list. In path mode a pick sets `?path=`; in name
  mode, `?project=`. The button is always shown, so that it can clear a
  filter that a URL or the header set.
- **Conversation header, "List" menu** (Claude Code sessions with a
  path): "Show only this project" and "Show all projects"; name mode
  also has "Show only this folder". The label is "Filter list" when no
  project filter is on, "List: this project" (or "List: this folder" in
  name mode) when the filter shows this conversation's project, and
  "List: other project" for any other project filter.
- This filter is separate from the search scope pin (Section 3), which
  dims rows and does not hide them.

**Empty state:** when the filters hide every loaded row, the list names
each active filter ("All 12 conversations hidden by project=foo and
last 1 day."). It gives a button for each filter that it can clear:
"Clear active filter", "Show all projects", and "Show older sessions"
(which sets Forever).

**Group sessions by project** (the folder-tree checkbox):

- The list groups only when the checkbox is shown and checked. It is
  shown for the sources "All Agents", "Claude Code", "Codex", and
  "Antigravity" (each source whose registry flag `has_projects` is true).
- Folders hold only the filtered rows. A folder with no visible row is
  not shown, and its count is its number of visible rows.
- In path mode, each folder is one path: its header shows the picker's
  label, and its tooltip shows the path. In name mode, a folder is one
  name.
- **Folder order:** a folder takes the value of its first session in the
  chosen sort order: the largest value for a descending sort, the
  smallest for an ascending sort. A tie sorts by folder name, A to Z.
  - Last Activity: `updated_at`. Start Time: `created_at`.
  - Title: `name`, ignoring case. Project: the folder's label.
- Inside a folder, starred rows come first.
- Keyboard navigation (`j`/`k`, arrows) follows the display order,
  folder by folder, and skips the rows of a collapsed folder.

**Layout:** the list keeps a minimum height of 12rem (about two rows).
On a short screen, the block of controls above it scrolls; with
"Filters and Sorting" closed, the list starts right below the search
field. Before
2026-10-25, the controls and two banners could leave the list 0 px high,
with no row shown.

### Workspace / org filter

When the captured credentials cover ≥2 organizations, the sidebar
renders a workspace `<Select>` between the source filter and sort
controls. The slot is reserved (`h-9`) even with one org so the layout
doesn't shift mid-stream when a second org appears.

- When the user selects a workspace, the list and the Search Pane show
  only the conversations of that workspace.
- A remote Cowork task belongs to the workspace that Refresh fetched it
  from. Its sidecar records that workspace as `organizationId`.
- The list groups a remote task under its workspace **name**, which the
  fetch records in the task's sidecar (`organizationName`). A task fetched
  before 2026-10-23 gets the name at the next Refresh; until then it shows
  as "Workspace (<uuid prefix>)".
- A local Cowork session has no workspace. Claude Desktop stores it under
  an internal org directory that does not match a workspace. Thus, the
  list shows local Cowork sessions only when "All workspaces" is
  selected.
- Claude Code sessions also have no workspace.

### Theme

- Three options: **light**, **dark**, **system**.
- Cycled via the icon button in the sidebar footer (Sun → Moon → Monitor
  → Sun ...).
- "System" follows `prefers-color-scheme` and reacts live to OS changes.
- Persisted per-user (Section 10).

### Signed-in account (sidebar footer)

The bottom of the sidebar shows the Anthropic account that the captured
credentials belong to, as claude.ai and Claude Desktop do. A user with a
work account and a personal account can see whose archive Refresh
fetches.

- **Where:** a row in the sidebar footer, above the Settings, Activity,
  theme, and Export buttons. It is a region named **Signed-in account**.
  Settings and Activity are icon buttons with tooltips, so the whole row
  fits the 320 px sidebar.
- **Avatar:** a circle with the account's initials: the first letter of
  the first and the last word of the name that contain a letter
  ("Ada Lovelace @ Engines.co" → "AE"). A one-word name gives one letter.
  With no name, the first letter of the email.
- **First line:** the display name, else the full name, else the email.
- **Second line:** `email · workspace`, where the workspace is the
  primary org from the credentials. A missing part and its `·` are left
  out. When the email is already the first line, the second line is the
  workspace alone.
- No credentials, or no initials to show: the avatar shows a person icon.
- Long text truncates with an ellipsis. Each line's `title` tooltip holds
  its full text.
- **No credentials:** first line "Not signed in", second line "Click
  Refresh to sign in".
- **Lookup failed** (expired session, offline): the first line is the
  workspace name if known, else "Signed in". The second line is the
  error message from `/api/account`, such as "Session expired. Click
  Refresh to sign in again."
- **Credentials file corrupt** (`/api/account` answers 503): first line
  "Account unavailable". The second line is the reason from the server,
  such as "Credentials file is corrupt: … Re-run capture to refresh
  credentials." Its `title` tooltip holds the full text. The request is
  not retried, because the file does not fix itself.
- **Freshness:** read from `GET /api/account`. The row is refetched when
  Refresh captures new credentials, and again when a Refresh pipeline
  completes, because the new credentials can belong to a different
  account. The fetch after a capture can fail, so the capture alone
  refetches the row.
- **Failed lookup retry:** while the row shows a lookup failure, the app
  asks again every 60 seconds, the interval at which the server retries
  claude.ai. A successful lookup stops this.
- **Loading / other endpoint error:** the row keeps its height and shows
  no text, so the footer does not shift.

### Quit (power button)

The user can stop the Claude Explorer server from the app itself. This
matters most when the macOS app, the Windows Start-menu shortcut, or the
Linux menu entry started the server, because no terminal is open to
press Ctrl+C in.

- **Where:** the sidebar footer, at the right end of the button row: an
  icon button with a power icon, named **Quit Claude Explorer**.
- **Confirm first:** clicking it opens a dialog titled **Quit Claude
  Explorer?** with the text "This stops the Claude Explorer server. Open
  Claude Explorer again to restart it." Buttons: **Cancel** and **Quit**.
  Cancel, Esc, or a click outside closes the dialog and changes nothing.
- **Refresh running:** the dialog adds "A Refresh is running. Quitting
  interrupts it; the next Refresh picks up where it stopped."
- **Quit:** sends `POST /api/shutdown`. On success the app closes a
  running Refresh stream, and then the whole page is replaced by a screen
  with the heading **Claude Explorer has stopped** and the text "You can
  close this tab." The stopped page sends no more requests, so no
  connection-lost warning appears.
- **Screen readers:** the stopped screen moves focus to its heading, and
  the text "You can close this tab." is in a polite status region.
- **Other tabs:** every other open Claude Explorer tab in the same
  browser and at the same address (for example
  `http://localhost:8765`) shows the same stopped screen at once, instead
  of the "Connecting to Backend" or "Connection Failed" dialog. A browser
  without `BroadcastChannel` shows the stopped screen only in the tab
  that quit.
- **Failure:** if the request fails, the dialog stays open and shows
  "Could not stop the server." with the reason. The app keeps working.
  If the server does not answer within 10 seconds, the reason is "The
  server did not answer within 10 seconds.", and Cancel works again.
  A server that `uvicorn --reload` or `--workers` started refuses with
  "This server runs under a supervisor (uvicorn --reload or --workers).
  Stop it with Ctrl+C in its terminal."
- **Launchers:** the macOS app quits itself when the server it started
  stops, and the Windows tray icon goes away. A server started from a
  terminal exits back to the prompt. The background image-cache watcher
  is a separate job and keeps running.
- **Quit during the first search-index build:** the build stops after
  the conversation in progress, so the server exits promptly. Search
  keeps working without the index until the next start, which indexes
  the rest. The same holds when the disk is almost full (less than 200 MB
  free): the build stops, and search works without the index.
- **First start after an upgrade with a new index format:** the index is
  built again in a new file. Search works at once, but slower, until the
  build ends. The old file goes away after 7 days without use.

### Sort controls (sidebar AND search panel)

Both panes share the same four sort fields:

- **Last Activity** (`updated_at`) — default.
- **Start Time** (`created_at`).
- **Title** (`name`).
- **Project** (`project`).

Each pane has its own sort state. The search panel's sort can differ
from the sidebar's so the user can scan, e.g., the most recent matches
without disturbing their list ordering.

### Composable filters (named title filters)

Saved title filters use a composable graph model. Two kinds of node:

- **Atoms** carry one set of patterns plus a **Behavior** (`hide` /
  `show-only`), a mode (`glob` / `regex`), and a **Match on** target
  (default Title). Ticket matches the session's ticket keys
  (`owner/repo#84`, `#84`); Entrypoint matches the raw launcher value
  (`cli`, `codex_cli_rs`). A session with no value for the target
  matches no pattern, so Hide keeps it and Show only drops it (issue #93). The Behavior controls
  what happens to a conversation that matches at least one of the
  atom's patterns: *Hide matches* drops it; *Show only matches* keeps
  it (and drops everything else).
  - **Target:** an atom tests one field: Title (the default), Ticket,
    Entrypoint, Message text, Project, Source, Machine, Active within, or
    State. The help text and the summary name what the target matches
    ("Shows only conversations whose message text matches any of: …"), from
    one map in `ManageFiltersModal.tsx`. Active within has its own summary:
    "Shows only conversations with activity in the last 1d." (or "Hides …").
  - For the Title target, patterns match the exact title text,
    case-insensitively. A title such as `⚡ Weekly report` starts with
    the emoji, so `^Weekly` does not match it. Write `Weekly report$`
    or `^⚡ Weekly report$`. The list draws that emoji in gray, but it is
    still part of the title (see "Emoji in titles").
  - **Glob:** `*`, `?`, and `[abc]` work as in a shell, and a pattern
    with them must match the whole title. A pattern without them
    matches anywhere in the title.
  - **Glob anchors:** a leading `^` or a trailing `$` anchors the
    pattern at that end, as in a regex. `^Daily digest$` matches only
    the title "Daily digest".
    - Everywhere else, `^` and `$` are literal: `$5 ^up` matches titles
      that contain "$5 ^up".
    - A pattern of anchors only (`^`, `$`, `^$`) is literal.
    - A backslash escapes nothing in glob mode. To match a literal `^`
      at the start or `$` at the end, write it twice: `^^caret`,
      `costs $$`.
    - With `*`, `?`, or `[`, the anchors change nothing:
      `^Weekly*report$` is the same as `Weekly*report`.
  - **Regex:** a JavaScript regular expression. An invalid regex
    matches nothing.
- **Groups** combine other named filters. A group is either *match all
  of these* (every member must pass) or *match any of these* (at least
  one member must pass). Groups can reference atoms or other groups.
  **Groups carry no Behavior of their own** — they are pure
  combinators over their children's keep/drop decisions. To "hide a
  combination", either author a single atom whose patterns enumerate
  the combination, or build a group whose children are all hide-atoms
  (the combination semantics fall out of each child's own keep/drop).

The UI deliberately avoids AND/OR jargon — the radio labels are *"Match
all of these filters"* and *"Match any of these filters"*.

#### One active filter

At most one filter is active at a time. The sidebar's active-filter
`<Select>` (between the title-search input and the source filter) shows
every enabled named filter; selecting one sets it as the active filter.
The sentinel option **All conversations** maps to no active filter
(nothing is filtered out).

#### Enabled / disabled

Every filter has an `enabled` boolean.

- A disabled filter never appears in the active-filter `<Select>` and
  cannot be selected as active.
- Disabled members are dropped from a group's quantifier *before* the
  match runs. A `match: 'any'` group containing a single disabled
  member therefore does NOT pass for everything; the disabled member is
  removed first, and the resulting empty group passes (see "least
  surprise" rule below).
- If the active filter itself is disabled it becomes a no-op (treated as
  "no filter active") instead of throwing.

#### Least surprise: empty filters pass

- An atom with zero patterns passes for every conversation.
- A group with zero members (or a group whose members are all disabled
  / all orphans) passes for every conversation.

#### Manage Filters modal

The `Manage filters` button opens a two-pane modal: list of saved
filters on the left, editor for the selected filter on the right.

- **Atom editor**: name, Behavior (*Hide matches* / *Show only
  matches*), mode (glob/regex), patterns (one per line), enabled
  toggle. The Name input auto-fills
  from the first usable pattern (≥3 alphanumeric chars after stripping
  glob/regex meta-characters) until the user manually edits the name;
  clearing the name resumes auto-fill.
  - A help line under the patterns gives the rules of the current mode.
    It changes when the user picks the other mode.
  - The summary line under it repeats the Behavior and the patterns.
- **Group editor**: name, match radio (*all of these* / *any of these*),
  enabled toggle, member chips with an "Add member" `<Select>`. The Add
  member options exclude (a) self and (b) any node that would create a
  cycle.
- **The enabled checkbox of the open filter:** the row and the editor show
  the same value, and a click on either one changes both.
  - While a saved filter is open in the editor, a click on its row's
    checkbox changes only the editor's draft. Save keeps the change, and
    Cancel undoes it in both places.
  - On any other row, a click saves the change at once.
- **"Used by:" line** sits directly under the name input and lists the
  groups that reference the current filter. Deletion is blocked while
  the filter is referenced; the block message names the referencing
  group(s) inline.

#### Canonical example: hiding cron-style chatter

The least-friction way to hide several unrelated patterns is one atom
with Behavior=*Hide matches* and every pattern listed (one per line).
For example: a single atom named `cron jobs` with patterns
`Scan Gmail for meeting invites*` and `*automated run of a scheduled
task*` hides every matching conversation in one node. Groups are only
needed when the user wants to combine separately-named, separately-
toggleable filters.

#### Cycle defense

- The Add-member `<Select>` hides candidates that would introduce a
  cycle, so the editor cannot save a cyclic graph.
- The runtime evaluator carries a `visited` set; a cycle introduced by
  manual edit of the prefs file short-circuits to "no-op" rather than
  blowing the stack.

#### Migration from the legacy `pinned` model

Older builds used a flat `Filter[]` plus a separate `pinned` boolean
per filter, with seeding code that copied pinned filters into a
session-only `activeFilterIds[]`. On the first load with the new code,
the app migrates legacy state once:

- Each legacy filter becomes an `AtomFilter` (drop `pinned`).
- The previously-pinned atoms become children of a single
  `GroupFilter` named **Default (migrated)**.
- The new active filter is the migrated group when at least one filter
  was pinned, otherwise null.
- The legacy `savedFilters` and `activeFilterIds` keys are explicitly
  nulled in the migration PATCH so the backend's per-key overwrite
  clears them.
- A sentinel `filters._migratedV1: true` is set so subsequent mounts
  skip migration.

A second one-time migration (`_migratedV2: true`) carries v1 atoms
forward to the Behavior model: each atom's previous `polarity:
'include'` becomes `behavior: 'show-only'`, and `polarity: 'exclude'`
becomes `behavior: 'hide'`. Groups are unchanged — they had no
polarity in v1 and gain no Behavior in v2. Saved filters survive the
migration with their previous semantics intact.

After a successful migration the sidebar renders a one-time amber
**Composable filters banner** above the conversation list:

> Filters are now composable. Your previously-pinned filters are
> grouped under **Default (migrated)** — your active filter. Click
> *Manage filters* to review.

The banner has a single dismiss control (`×`) that writes
`filters.migrationBannerDismissed: true` through the same preferences
PATCH path. Dismissed state survives reload. Fresh installs never see
the banner because `_migratedV1` is left at `false` when no legacy
state was found.

### Help modal

- `?` opens it (suppressed inside inputs).
- The modal title says "Keyboard Shortcuts" and the body shows the
  shortcuts for the user's current keyboard mode (Section 12).
- Esc dismisses it.

### Loading & empty states

- Conversation list: skeleton rows while `isLoading`; "No conversations
  yet" when truly empty; "No conversations found" when search filters
  hide everything.
- Conversation detail: `LoadingState` while fetching;
  "Conversation not found" on 404; `HintState` when the sidebar
  selection differs from the URL (so a stale conversation isn't shown
  while the user navigates with j/k).
- SearchPanel: "Type at least 2 characters to search" for query length
  &lt; 2; "Searching…" with a spinner while in flight; "No matches for
  &lt;query&gt;" only after the request settles with zero results.
