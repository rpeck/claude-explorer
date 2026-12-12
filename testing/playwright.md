# Testing: Playwright and end-to-end tests

Part of [TESTING.md](../TESTING.md). Read this file when you write or debug an end-to-end spec.

## 3 · Playwright-specific gotchas

These problems caused failures in this project. This section records them so that the next agent does not learn them again.

### `toBeVisible()` does not detect ancestor clipping

Playwright's `toBeVisible()` checks three conditions:

- The bounding box is not empty.
- `display !== 'none'`.
- `visibility !== 'hidden'`.

An ancestor with `overflow: hidden` does not change any of these conditions. The element's own box stays non-empty, and its computed style does not change.

`toBeInViewport()` has the same blind spot. It checks intersection with the **browser viewport**, not with an inner scroll container.

A row-anchored bounding-box check (button inside row) also does not help. If the same ancestor clips the row, the row and the button are both inside the row's logical box. The ancestor clips them together.

**Fix: use a helper that goes up to the nearest `overflow:hidden|auto|scroll|clip` ancestor and asserts containment.**

```ts
async function expectInsideClipAncestor(target: Locator, label: string) {
  const result = await target.evaluate((el) => {
    const t = el.getBoundingClientRect()
    let n: Element | null = el.parentElement
    while (n) {
      const cs = getComputedStyle(n)
      const isClippy = (v: string) =>
        v === 'hidden' || v === 'auto' || v === 'scroll' || v === 'clip'
      if (isClippy(cs.overflowX) || isClippy(cs.overflowY)) {
        const r = n.getBoundingClientRect()
        return { t: { x: t.left, y: t.top, w: t.width, h: t.height },
                 a: { x: r.left, y: r.top, w: r.width, h: r.height,
                      tag: n.tagName,
                      cls: typeof n.className === 'string' ? n.className.slice(0, 80) : '',
                      ox: cs.overflowX, oy: cs.overflowY } }
      }
      n = n.parentElement
    }
    return { t: { x: t.left, y: t.top, w: t.width, h: t.height }, a: null }
  })
  expect(result.a, `${label}: no overflow-clipping ancestor found`).not.toBeNull()
  const t = result.t, a = result.a!, eps = 1
  expect(t.x, `${label}: clipped on the left by ${a.tag}.${a.cls}`).toBeGreaterThanOrEqual(a.x - eps)
  expect(t.x + t.w, `${label}: clipped on the right by ${a.tag}.${a.cls} (overflow-x: ${a.ox})`).toBeLessThanOrEqual(a.x + a.w + eps)
  expect(t.y, `${label}: clipped on the top by ${a.tag}`).toBeGreaterThanOrEqual(a.y - eps)
  expect(t.y + t.h, `${label}: clipped on the bottom by ${a.tag} (overflow-y: ${a.oy})`).toBeLessThanOrEqual(a.y + a.h + eps)
}
```

The reference implementation is in `frontend/e2e/spec-filters-trash-visible.spec.ts`. If you need it in more than one spec, move it into a shared helper at `frontend/e2e/helpers/clipAncestor.ts`.

### Add `.hover()` or `.click()` as an actionability cross-check

Playwright's actionability checks include "element is at the click point". A clipped element fails this check. Add a `.hover()` after the static assertions. The hover checks the "user can reach this" property end-to-end.

```ts
await deleteButton.hover({ timeout: 2000 })
```

Use this in every test that asserts "the user can interact with X". It is cheap, and it is independent of the static checks.

### shadcn `<Select>` quirks

- The Select trigger renders as `role="button"`, not as `role="combobox"`.
  - Prefer `getByLabel(/…/i)` for the trigger.
  - The only acceptable test-id fallback is `data-testid="active-filter-select"`. The spec names the picker structure unambiguously.
- The options are in a Portal with mount animations. Always use this sequence:
  ```ts
  await trigger.click()
  await expect(page.getByRole('option', { name: /…/i })).toBeVisible()
  await page.getByRole('option', { name: /…/i }).click()
  ```
  A bare `.click()` on an option races the mount.

### Radix `<ScrollArea>` quirks

- The Radix `<ScrollArea>` Viewport wraps its content in `style="display: table; min-width: 100%"`.
  - This wrapper sizes itself to the content width.
  - Rows can then overflow past the bounded width of the Viewport.
  - The outer `overflow: hidden` then clips the right end of the rows.
- Fix this problem at the use site. Append `[&>div>div]:!block` to the `className` of the ScrollArea.
  - This arbitrary-selector override forces the Radix wrapper to `display: block`.
  - The wrapper then inherits the bounded width of the Viewport.
- For the canonical application and its comment, see the ScrollArea in `ManageFiltersModal.tsx`.

### Radix `<RadioGroup>` `.check()` races controlled-component re-renders

- Playwright's `.check()` clicks the radio. Then it asserts `aria-checked="true"` before it returns.
- Radix `<RadioGroupItem>` changes `aria-checked` only after the `value` prop of the parent `<RadioGroup>` changes. That change needs three steps:
  1. The consumer's `onValueChange` handler fires.
  2. The React state setter runs.
  3. A re-render completes.
- If the setter goes through TanStack Query's `useMutation` (for example, `usePreferences`), the re-render occurs on a microtask. Under parallel-worker load, that microtask often loses the race against the post-assertion of `.check()`.
- Symptom: the test fails with `Error: locator.check: Clicking the checkbox did not
  change its state`.
  - The locator log shows `aria-checked="false" data-state="unchecked"` after the click action succeeded.
  - The test passes on retry, so the failure shows as "flaky", not as "failed".
  - This problem is easy to miss until the suite runs often enough to use up the retry budget.
- Fix: use `.click()`. Then verify the state through the durable side effect that you actually care about:
  - the PATCH body
  - a downstream DOM change
  - an aria-checked assertion after `waitForResponse`

  Pattern:
  ```ts
  // WRONG: races the controlled-component update
  await radioGroup.getByRole('radio', { name: 'Bundle Obsidian' }).check()

  // RIGHT: click, then verify via the durable signal
  const patch = page.waitForResponse((r) =>
    r.url().endsWith('/api/preferences') && r.request().method() === 'PATCH'
  )
  await radioGroup.getByRole('radio', { name: 'Bundle Obsidian' }).click()
  await patch
  await expect(radioGroup.getByRole('radio', { name: 'Bundle Obsidian' })).toBeChecked()
  ```
- The rule applies to every Radix primitive that wraps a controlled component with an asynchronous state setter:
  - `RadioGroup`
  - `Switch`
  - controlled `Checkbox`
- A native HTML `<input type="checkbox">` updates synchronously. `.check()` stays safe for it.
- If the radio state is in plain `useState` with no async mutation, `.check()` can work. But `.click()` plus a post-assertion is the safer default.
- These project files already use the fix:
  - `preferences-cross-context.spec.ts`
  - `settings.spec.ts`
  - `markdown-export-mode-unified.spec.ts`

### Strict-mode locator collisions

Playwright runs locators in strict mode by default. If a query matches more than one element, the query fails. These are the common problems:

- `getByText('Foo')` matches every visible occurrence. Use one of these fixes:
  - Use `.first()` deliberately.
  - Scope the query to a parent (`page.getByRole('dialog').getByText('Foo')`).
  - Add a more specific selector.
- `getByRole('combobox')` matches every `<Select>` trigger, every `<input role=combobox>`, and similar elements. Always pair it with `{ name: /…/i }`, or scope it to a parent.

### Register every `/api` route after `mockBackend` (LIFO)

**Rule:** a test registers its own `page.route('**/api/…')` after its `mockBackend()` call, never before.

- Playwright runs route handlers in LIFO order: the handler that registered last runs first.
- `mockBackend` registers a route for nearly every `/api` path, and a catch-all for the rest. So an `/api` route that a test registers before `mockBackend()` never runs, whatever its path.
- On 2026-10-24 four tests checked nothing for this reason: the three `connection-status-reload` tests (their slow `/api/config` never ran) and the `/settings` auto-promote test (its held search never ran). A fifth, `cc-image-lightbox`, opened its lightbox on a 404 image.
- `backend/tests/test_e2e_spec_rules.py` rejects an `/api` route before `mockBackend()` in the same test.
- When a test holds a route, also assert that the route answered (a call counter). Then the test cannot become vacuous again unnoticed.

Some tests seed `mockBackend({ preferences: ... })` and also intercept later PATCH bodies. In these tests, register the `page.route('**/api/preferences')` spy after the seed.

- Playwright runs route handlers in LIFO order. The handler that registered last wins.
- If you register the spy before `mockBackend`, the seed mock catches the request. The spy then never fires.

```ts
await mockBackend({ preferences: seedBlob })
const patchBodies: any[] = []
await page.route('**/api/preferences', (route, req) => {
  if (req.method() === 'PATCH') patchBodies.push(JSON.parse(req.postData() ?? '{}'))
  route.continue()
})
```

### The `mockBackend` catch-all starts last

The shared `mockBackend` answers an unmocked `/api/*` request with a 500, so that a leak fails the test. This catch-all starts only after `mockBackend` registers its last route.

- An open page sends requests while `mockBackend` registers its routes. Until the end of the registration, such a request goes on to the network.
- Before 2026-10-23 the catch-all started first. A request sent during the registration got a 500, and the console gate failed the test. `keyboard-nav-smoke.spec.ts` failed this way in about 1 of 4 runs at 8 workers.
- `mock-backend-registration.spec.ts` holds the registration open and sends a request in that time.

### No `waitForTimeout`: wait for a signal

**Rule:** no spec calls `page.waitForTimeout()`. `backend/tests/test_e2e_spec_rules.py` rejects it.

A fixed sleep fails in one of two ways:
- **Too short on a slow runner:** the test acts before the app is ready, and it is flaky.
- **A "nothing happened in N ms" check:** it proves nothing, because the event may come later. On 2026-10-24 three such tests passed against the bug they were written for.

Wait for one of these signals instead (`e2e/fixtures.ts`):

| Signal | Use it when |
|---|---|
| `waitForScrollQuiet(page)` | a jump, a toggle, or a click scrolled the stream: no correction is pending, and `scrollTop` was still for 3 frames |
| `waitForKeyboardShortcuts(page, mode)` | the test presses keys right after a page load |
| `page.clock.install()`, then `runFor(ms)` | the app's own timer decides the result: toast durations, debounces, retry delays, the 2 s highlight cleanup, `AbortSignal.timeout` |
| `recordHistory` / `historyRecord` | the URL must not bounce: every `pushState` is recorded in the page |
| `recordJumps` / `expectNoRevert` | the "Match N of M" live region must not go back, even for a moment |
| `watchConnectionDialog` / `connectionDialogSeen` | the connection dialog must never appear |
| `recordPreferencePatches` / `preferencePatchesSent` | a preferences PATCH must not be sent; it counts at the `fetch` call |
| `nextFrames(page)` | work that the current frame scheduled (ResizeObserver callbacks, passive effects) has run |
| `<html data-keyboard-shortcuts>`, `data-connection-state`, `data-connection-retries`, `data-filters-migration` | DOM signals that the app writes in an effect, for states that the UI does not show |
| a held route plus `expect.poll` on its flag or counter | a request must be in flight, or a later answer must arrive |

Prove a new negative check with a mutation: put the bug back, and the test must fail.

### A time window needs the fake clock

**Rule:** a test that turns on a time window installs the fake clock before `page.goto`. Use `startClock(page)` from `e2e/sidebar-list-filters.helpers.ts`, or `page.clock.install`, `setFixedTime`, `setSystemTime`, or `pauseAt`.

- A time window is `listRecentOnly: true` in the seeded preferences, or `pickTime(page, …)` with any option except "Forever".
- The date helpers (`hoursAgo`, `daysAgo`) count back from the fixed `NOW`. The page measures the window from its own clock. On the real clock, the rows leave the window some days after `NOW`, and the test fails from that day.
- Accordion test 46 failed this way from 2026-10-28 (issue #45). It passed for only two days after commit 944de2ca added it.
- `backend/tests/test_e2e_spec_rules.py` rejects a test with a time window and no clock call. The call can be in the test, or in a local helper function that the test calls.
- The fake clock holds across `page.reload()`. Playwright installs it again in each new document, and its time runs on from the install time.

### The subagent specs: synthetic data, on any machine

To run the specs of the subagent viewer (issue #46) on a fresh checkout, run this from the repository root:

```bash
uv sync --extra dev && cd frontend && npm ci && npx playwright install chromium && npx playwright test e2e/subagent e2e/agent-route e2e/activity-wiring
```

The next time, only the last command is necessary.

- **Data:** every session is made up. `playwright.config.ts` starts two backends: one on the committed fixtures, and one on the sessions that `backend/tests/fixtures/subagents_e2e.py` generates. The specs named `subagents-*.spec.ts` that import `subagents-real.helpers.ts` run on the second one, with no mock of a data route.
- **Your own sessions stay private.** Both backends start through `backend/tests/e2e_server.py`, which gives them an empty home folder. It also refuses each read in your real `~/.claude`, `~/.codex`, `~/.claude-explorer`, and Claude Desktop folder. `subagents-synthetic-data.spec.ts` checks it, and each spec on the second backend fails if a read was refused.
- **A new spec** imports `test` from `subagents-real.helpers.ts`. Add its session to `subagents_e2e.py`.

## 5.15 · E2E tests MUST assert zero unexpected console errors / warnings

A Playwright e2e test that asserts only on DOM state is half-blind. The same is true for a Playwright MCP investigation.

- A page can have the right elements in the right place.
- At the same time, the page can emit red errors. These errors can:
  - crash a different code path
  - leak unhandled promises
  - fire React warnings that correlate with a real bug
- A test that passes on the DOM but fails on the console is exactly the failure mode that the user finds first in a manual test.

**Incident**: the 2026-05-24 settings-page flash-and-disappear regression.

- My Playwright check confirmed four things:
  - The URL stays at `/settings`.
  - The `[data-section="markdown-export"]` exists.
  - The new checkbox toggles.
  - `localStorage` updates.
- All four checks were green.
- The user opened the same page in their browser and reported "flashes on and disappears".
- The problem was visible on the first manual test, because the user's console had errors that my check never asserted on.

**Rule**: every Playwright spec must fail on an unexpected console error or warning. The only exceptions are the patterns in an explicit allowlist.

`frontend/e2e/fixtures.ts` does this for every spec. It defines `consoleAssertions` as an automatic fixture (`{ auto: true }`), which checks the console after each test.

- A spec gets the check when it imports `test` from `./fixtures`, not from `@playwright/test`.
- On 2026-09-25, all 113 specs do this.
- To allow a message in one test, push a pattern into `consoleAssertions.allowlist` in that test.

The fixture follows this pattern (shortened):

```typescript
import { test as base } from '@playwright/test'

type ConsoleCapture = { errors: string[]; warnings: string[] }

const ALLOWED_NOISE = [
  /\[vite\] (connecting|connected)/,
  /Download the React DevTools/,
  // Each addition needs a comment naming the source + reason it's tolerated.
]

export const test = base.extend<{ consoleCapture: ConsoleCapture }>({
  consoleCapture: async ({ page }, use) => {
    const cap: ConsoleCapture = { errors: [], warnings: [] }
    page.on('pageerror', e => cap.errors.push(`pageerror: ${e.message}`))
    page.on('console', m => {
      const text = m.text()
      if (ALLOWED_NOISE.some(rx => rx.test(text))) return
      if (m.type() === 'error') cap.errors.push(text)
      else if (m.type() === 'warning') cap.warnings.push(text)
    })
    await use(cap)
    if (cap.errors.length > 0) {
      throw new Error(`Unexpected console errors:\n  ${cap.errors.join('\n  ')}`)
    }
    if (cap.warnings.length > 0) {
      throw new Error(`Unexpected console warnings:\n  ${cap.warnings.join('\n  ')}`)
    }
  },
})
```

**Rule for Playwright MCP investigation** (interactive debugging):

- After every navigation and after every meaningful action, call `mcp__playwright__browser_console_messages({ level: 'warning', all: true })`.
- Errors that fire during a navigation tell you which navigation broke. If you check only at the end, you lose the timeline.
- A clean `level: 'error'` response is not enough. React warnings often correlate with the bug under investigation. Examples of these warnings:
  - missing keys
  - missing `aria-describedby`
  - effect-dependency drift

**Allowlist hygiene**:

- The allowlist is explicit. It is not a blanket skip.
- Each pattern has a comment that names the source and the reason that the pattern is tolerated.
- A new pattern in the allowlist is a code-review checkpoint.

The framing of [§5.13](backend-contracts.md) and [§5.14](backend-contracts.md) also applies here:

- An assertion that "the DOM has X" pins an implementation rule.
- An assertion that "the console has no errors" pins the user-observable contract.
  - The developer who opens the browser dev tools is part of the contract.
  - Red text in the dev tools is a bug.
- Both assertions are required.

## 5.17 · Specs with a local `mockBackend(page)` MUST mock `/api/preferences`

Some specs define their own local `async function mockBackend(page)` helper. These specs do not use the shared `mockBackend` fixture from `frontend/e2e/fixtures.ts`. Each of these specs must also mock `**/api/preferences`.

If this mock is missing, these problems occur:

- GET/PATCH/PUT `/api/preferences` falls through the Vite dev-server proxy to the e2e backend.
  - The e2e servers use their own ports (`playwright.config.ts`): 18765 and 15173 plus an offset of 0 to 999 that comes from the worktree path. `E2E_API_PORT` and `E2E_WEB_PORT` override them.
    - Before 2026-10-21 they used 8765 and 5173, so a local run could reuse the installed app on 8765, with a real archive.
    - Until 2026-11-26 every worktree used 18765 and 15173. A local run then reused the servers of a run in another worktree, so it tested that worktree's code, and when those servers stopped, Vite reloaded the page mid-test (issue #98).
- Prefs persist across browser contexts and leak from one test into another. Examples of these prefs:
  - `rightPaneTab`
  - `searchPanel.isOpen`
  - `showCompactions`
  - `showToolCalls`

The 2026-06-01 recovery found this problem as the root cause of every flake that remained after the Tailscale fix. These specs had the flakes:

- bookmarks
- compact-markers
- cowork-multi-org
- force-refetch
- per-bubble-tools
- redownload-conversation
- url-navigation
- search-compact-auto-expand
- connection-status

The symptom has this shape:

- An assertion fails because a UI toggle or a panel state from a sibling test persists into the first render of the current test.
- The failure looks like a UI race. The root cause is server-side state.

Use the shared helper:

```ts
import { installLocalPrefsMock } from './fixtures'

async function mockBackend(page: Page) {
  // ... other route mocks ...
  await installLocalPrefsMock(page)                            // empty prefs
  await installLocalPrefsMock(page, { rightPaneTab: 'search' }) // seeded
  // ... rest of the mocks ...
}
```

The helper supports these methods:

- GET returns the current blob.
- PATCH merges the body into the blob.
- PUT overwrites the blob.
- All other methods return 405.

The helper keeps the status-quo behavior. Existing call sites have no migration cost.

**Rule for new specs**: if you write a local `mockBackend(page)`, audit your route mocks for `/api/preferences` coverage as part of the PR review. If `/api/preferences` is missing, the spec has a Vite-proxy leak. That leak can cause a flake in the next sibling test that toggles a pref.

The shared `mockBackend` fixture from `fixtures.ts` already sets up its own prefs mock with the same shape. That fixture accepts the `preferences` and `sharedPrefsState` options. Specs that use the shared fixture do not need this helper.
