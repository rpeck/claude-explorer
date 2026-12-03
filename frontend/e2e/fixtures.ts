import { test as base, expect, type Page, type Request, type Route } from '@playwright/test'
import type {
  AccountResponse,
  AppConfig,
  AppConfigStats,
  ConversationDetail,
  ConversationSummary,
  ConversationTree,
  Message,
  MessageNode,
  OrgsResponse,
  SubagentGraph,
} from '../src/lib/types'

/**
 * Shared Playwright test fixtures for the article ↔ test coverage suite.
 *
 * Why this exists:
 *   - Clipboard tests (Cmd+C copy paths) need explicit browser-context
 *     permissions or they fail headless. Grant once for every spec.
 *   - Most specs ad-hoc reimplement `mockBackend()`; mock drift across
 *     files is a real risk. Centralize the backend mock here.
 *   - Mock payloads should match backend Pydantic shapes. We import the
 *     real TS types from `src/lib/types.ts` so any backend schema change
 *     that lands in TS surfaces as a type error in fixtures, not a flaky
 *     test in CI.
 *
 * Usage:
 *   import { test, expect } from './fixtures'
 *   test('something', async ({ page, mockBackend }) => {
 *     await mockBackend({ conversations: [...], detail: {...} })
 *     await page.goto('/')
 *   })
 */

/**
 * The home folder that the mocked `/api/config` reports as `home_dir`
 * (PLANS/2026.10.26-list-project-key.md). A fixture project path under it,
 * such as `/Users/tester/Source/app`, displays as `~/Source/app`; the older
 * fixture paths (`/w/...`, `/a/foo`, `/tmp/proj`) are outside it.
 */
export const E2E_HOME_DIR = '/Users/tester'

/** `/api/config` as the mock serves it: AppConfig plus `home_dir`. */
type E2EAppConfig = AppConfig & { home_dir?: string }

export interface MockBackendOptions {
  /** Defaults: data_dir='/tmp', home_dir=E2E_HOME_DIR, conversation_count = conversations.length */
  config?: Partial<E2EAppConfig>
  /** Sidebar list payload. Default: []. */
  conversations?: ConversationSummary[]
  /** Detail responses keyed by uuid. Tree payload synthesized if missing. */
  details?: Record<string, ConversationDetail>
  /** Tree responses keyed by uuid. Default: synthesize linear from messages. */
  trees?: Record<string, ConversationTree>
  /** Issue #46: GET /api/conversations/<uuid>/subagents, keyed by uuid. Default: an empty graph. */
  graphs?: Record<string, SubagentGraph>
  /** /api/orgs response. Default: authenticated single primary org. */
  orgs?: OrgsResponse
  /** /api/account response. Default: a signed-in account in "Personal". */
  account?: AccountResponse
  /**
   * Initial server-side preferences blob (the `data` field of the
   * `/api/preferences` envelope). Tests that need pre-populated prefs
   * pass them here; subsequent PATCH/PUT requests in the same test
   * mutate this state in-memory. Merged over `E2E_DEFAULT_PREFS`; a key
   * set to `undefined` here is left out of the blob.
   */
  preferences?: Record<string, unknown>
  /**
   * G1 audit — pass a caller-owned prefs state map so multiple Pages
   * (e.g. two browser contexts in a single test) can share the same
   * server-side prefs blob. Behavior:
   *   - When provided, mockBackend uses this object's `data` map for
   *     GET / merges PATCH bodies into it / overwrites it on PUT.
   *   - The `preferences` option is ignored in this mode (caller seeds
   *     the shared state directly, including `E2E_DEFAULT_PREFS`).
   *   - When NOT provided, behavior is unchanged: each call gets its
   *     own private state. Existing tests remain isolated by default.
   *
   * Used by `preferences-cross-context.spec.ts` to prove cross-context
   * persistence without spinning up a real uvicorn process.
   */
  sharedPrefsState?: { data: Record<string, unknown> }
  /** Optional extra route handlers (priority over the defaults). */
  extraRoutes?: (page: Page) => Promise<void>
}

export type MockBackendFn = (opts?: MockBackendOptions) => Promise<void>

/**
 * Console / page-error capture, attached automatically to every spec via the
 * `consoleAssertions` auto-fixture below. Tests can opt-in to inspect or
 * extend the allowlist by depending on `consoleAssertions` directly.
 */
export interface ConsoleCapture {
  errors: string[]
  warnings: string[]
  /** Live-allowlist hook: each entry is a regex tested against the message
   *  text. Caller-added entries apply only within the test that pushes them.
   *  Pre-populated with the project-wide noise allowlist defined inside the
   *  fixture (HMR connect handshakes, React DevTools install hint, etc.). */
  allowlist: RegExp[]
}

interface Fixtures {
  mockBackend: MockBackendFn
  consoleAssertions: ConsoleCapture
  stubAccountLookup: undefined
}

/**
 * Project-wide console-noise allowlist. Each pattern needs a comment naming
 * its source and reason for tolerance. Adding to this list is a code-review
 * checkpoint per TESTING.md §5.15.
 *
 * Tests can extend per-test by pushing into `consoleAssertions.allowlist`
 * inside the test body (the auto-fixture is invoked AFTER the test, so
 * mid-test additions take effect for that test only).
 */
const PROJECT_CONSOLE_ALLOWLIST: RegExp[] = [
  // Vite HMR client handshake — fires on every page load in dev.
  /\[vite\] (connecting\.{3}|connected\.)/,
  // React DevTools install hint — environment-level info message.
  /Download the React DevTools/,
  // MSW unhandled-request warnings only fire in vitest, not Playwright;
  // listed defensively in case a spec ever spins up the worker.
  /\[MSW\]/,
  // Tailscale / macOS routing-table flip mid-navigation. The OS swaps
  // routes when Tailscale re-associates or WiFi roams; any in-flight
  // subresource load dies with `net::ERR_NETWORK_CHANGED` even though
  // localhost is up. `withNetRetry` catches this at the action layer
  // and (since 2026-06-04) at the subresource layer too — it retries
  // until the routing tick passes. But Chromium has already written
  // the `Failed to load resource:` line to the console for each failed
  // subresource on every failed attempt, and that text persists past
  // the retry. The pattern is anchored on the specific OS-routing-tick
  // error class so §5.15 still catches every other Failed-to-load-
  // resource shape (404, 500, 503, etc.). CI Linux runners don't see
  // this class at all.
  /Failed to load resource:.*net::ERR_NETWORK_CHANGED/,
  // Our own mockBackend leakage guard writes `[mockBackend] Unmocked
  // API call leaked through:` — that IS the failure mode (route not
  // mocked); leave it as an error so it fails the test, NOT allowlisted.
]

/**
 * Per-test helper for error-path tests that deliberately mock a network
 * failure (404 / 401 / 504 / connection-refused) and then assert the app's
 * error UI. Chromium logs `Failed to load resource: ...` (or
 * `net::ERR_CONNECTION_REFUSED`) at the network layer regardless of how the
 * app handles the rejection — for `<img>` 404s especially, the app cannot
 * suppress it. §5.15 still fires on every OTHER console error or warning.
 *
 * Usage:
 *
 *   test('shows fallback on 404', async ({ page, mockBackend, consoleAssertions }) => {
 *     expectNetworkError(consoleAssertions, 404)        // image / fetch 404s
 *     // OR
 *     expectNetworkError(consoleAssertions, 'connectionrefused')
 *     // ...
 *   })
 *
 * Keep the regex tight: pass a specific status code (or the symbolic
 * `'connectionrefused'`) — never a bare `/Failed to load resource/`, which
 * would blind the guardrail to genuinely-swallowed errors.
 */
export function expectNetworkError(
  consoleAssertions: ConsoleCapture,
  kind: 404 | 401 | 403 | 504 | 'connectionrefused',
): void {
  if (kind === 'connectionrefused') {
    consoleAssertions.allowlist.push(/net::ERR_CONNECTION_REFUSED/)
    // The Failed-to-load-resource line precedes the ERR_CONNECTION_REFUSED
    // detail in some Chromium versions; allow both shapes.
    consoleAssertions.allowlist.push(/Failed to load resource:.*ERR_CONNECTION_REFUSED/)
    return
  }
  // Numeric statuses log as `Failed to load resource: the server responded
  // with a status of <code> (<reason>)`. Anchor on the status so a 404
  // allowlist does not also catch a 504 leak.
  const code = String(kind)
  consoleAssertions.allowlist.push(
    new RegExp(`Failed to load resource:.*status of ${code}\\b`),
  )
}

/**
 * Preferences that every e2e server-side prefs blob starts with, unless a
 * test overrides them.
 *
 * `listRecentOnly: false`: the Conversation List hides sessions older than
 * the last N hours by default (PLANS/2026.10.25-sidebar-list-filters.md),
 * and fixture dates are fixed in the past. Without this seed every list
 * spec would show an empty list. A test of the recent filter turns it on,
 * and sets the browser clock with `page.clock`.
 *
 * `sidebarFiltersOpen: true`: the sidebar's "Filters and Sorting" section
 * is closed by default (PLANS/2026.10.26-sidebar-filters-accordion.md),
 * and a closed section takes its controls out of the page. The seed keeps
 * them in the page for the specs that use them. A test of the section's
 * default omits it on purpose.
 *
 * A test that needs the app's own default (no saved value) passes the key
 * as `undefined`, for example `preferences: { listRecentOnly: undefined }`,
 * to `mockBackend`: the seed is copied through JSON, which drops
 * `undefined` keys.
 *
 * Specs with their own `/api/preferences` mock spread this into their
 * initial blob too.
 */
export const E2E_DEFAULT_PREFS: Readonly<Record<string, unknown>> = Object.freeze({
  listRecentOnly: false,
  sidebarFiltersOpen: true,
})

/**
 * Per-test in-memory `/api/preferences` mock for specs that define their
 * OWN local `mockBackend(page)` (i.e. NOT using the shared `mockBackend`
 * fixture from this file). Without this, GET/PATCH/PUT `/api/preferences`
 * falls through Vite's proxy to whatever backend happens to be running
 * on `:8765`, so prefs (`rightPaneTab`, `searchPanel.isOpen`,
 * `showCompactions`, …) persist across browser contexts and bleed
 * between tests.
 *
 * The 2026-06-01 recovery surfaced this as the root cause of every
 * remaining post-Tailscale-fix intermittent (bookmarks, compact-markers,
 * cowork-multi-org, force-refetch, per-bubble-tools, redownload-
 * conversation, url-navigation, search-compact-auto-expand, connection-
 * status). Each spec had its own local-prefs mock copy-pasted ~18 lines
 * verbatim; this helper consolidates them.
 *
 * Behavior:
 *   - GET  → returns `{ version: 1, data: prefs.data }` (current in-memory
 *     blob). The app rejects an envelope without `version` and then
 *     ignores every saved preference, so the seed would have no effect.
 *   - PATCH → merges the request body's `data` field (or the whole body
 *     as a fallback) into the existing prefs.
 *   - PUT  → overwrites the prefs blob with the request body's `data`
 *     field (or the whole body as a fallback).
 *   - other → 405 Method Not Allowed.
 *
 * Usage in a local mockBackend(page) helper:
 *
 *   await installLocalPrefsMock(page)                            // empty start
 *   await installLocalPrefsMock(page, { rightPaneTab: 'search' }) // seeded
 *
 * Specs that use the shared `mockBackend` fixture from this file do NOT
 * need this — the fixture already wires its own prefs mock with the
 * same shape (and accepts `preferences` / `sharedPrefsState` options).
 */
export async function installLocalPrefsMock(
  page: Page,
  initial: Record<string, unknown> = {},
): Promise<void> {
  const prefs: { data: Record<string, unknown> } = { data: { ...E2E_DEFAULT_PREFS, ...initial } }
  await page.route('**/api/preferences', async (route: Route) => {
    const req = route.request()
    const method = req.method()
    if (method === 'GET') {
      route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({ version: 1, data: prefs.data }),
      })
      return
    }
    if (method === 'PATCH' || method === 'PUT') {
      const body = (req.postDataJSON() ?? {}) as Record<string, unknown>
      const patch = (body.data ?? body) as Record<string, unknown>
      prefs.data = method === 'PUT' ? patch : { ...prefs.data, ...patch }
      route.fulfill({
        contentType: 'application/json',
        body: JSON.stringify({ version: 1, data: prefs.data }),
      })
      return
    }
    route.fulfill({ status: 405, body: 'Method Not Allowed' })
  })
}

const PRIMARY_ORG_ID = 'ae24ae66-4622-48e7-b4b3-1ab2c49f933d'

const DEFAULT_ORGS: OrgsResponse = {
  authenticated: true,
  orgs: [{ org_id: PRIMARY_ORG_ID, name: 'Personal', is_primary: true }],
}

const DEFAULT_ACCOUNT: AccountResponse = {
  authenticated: true,
  account_uuid: '00000000-0000-4000-8000-000000000001',
  email: 'ada@example.com',
  full_name: 'Ada Lovelace',
  display_name: 'Ada Lovelace',
  org_name: 'Personal',
  error: null,
}

/**
 * Build a ConversationSummary fixture. All fields default to safe sentinels;
 * pass overrides for whatever your test cares about.
 */
export function makeSummary(overrides: Partial<ConversationSummary> & { uuid: string }): ConversationSummary {
  return {
    name: 'Untitled',
    summary: '',
    model: 'claude-sonnet-4-6',
    created_at: '2026-04-01T10:00:00Z',
    updated_at: '2026-04-01T10:00:00Z',
    is_starred: false,
    message_count: 0,
    human_message_count: 0,
    has_branches: false,
    source: 'CLAUDE_AI',
    project_path: null,
    project_name: null,
    git_branch: null,
    organization_id: PRIMARY_ORG_ID,
    organization_name: 'Personal',
    subagents: [],
    ...overrides,
  }
}

export function makeMessage(overrides: Partial<Message> & { uuid: string }): Message {
  return {
    sender: 'human',
    text: '',
    content: [],
    created_at: '2026-04-01T10:00:00Z',
    updated_at: '2026-04-01T10:00:00Z',
    truncated: false,
    parent_message_uuid: null,
    attachments: [],
    files: [],
    ...overrides,
  }
}

export function makeDetail(
  summary: ConversationSummary,
  messages: Message[],
  overrides: Partial<ConversationDetail> = {},
): ConversationDetail {
  return {
    ...summary,
    messages,
    current_leaf_message_uuid: messages.length > 0 ? messages[messages.length - 1].uuid : '',
    file_path: null,
    compact_markers: [],
    ...overrides,
  }
}

/**
 * Wrap an array of SearchResult in the SearchResponse envelope shape
 * that `/api/search` now returns (plan §B). Per-spec route overrides
 * that used to pass `body: JSON.stringify([...])` should now pass
 * `body: searchEnvelopeJson([...])` so the response shape matches
 * what the frontend parses.
 *
 * The envelope's totals default to the array length with
 * `truncated: false`. Tests that care about the truncation footer
 * should pass `total` / `returned` / `truncated` overrides.
 */
export function searchEnvelope(
  results: unknown[],
  opts: { total?: number; returned?: number; truncated?: boolean } = {},
): {
  results: unknown[]
  total_messages_matched: number
  returned_messages: number
  truncated: boolean
} {
  const returned = opts.returned ?? results.length
  const total = opts.total ?? returned
  return {
    results,
    total_messages_matched: total,
    returned_messages: returned,
    truncated: opts.truncated ?? returned < total,
  }
}

export function searchEnvelopeJson(
  results: unknown[],
  opts: { total?: number; returned?: number; truncated?: boolean } = {},
): string {
  return JSON.stringify(searchEnvelope(results, opts))
}

function synthesizeTree(detail: ConversationDetail): ConversationTree {
  // Linear chain: each message has at most one child.
  let chain: MessageNode[] = []
  for (let i = detail.messages.length - 1; i >= 0; i--) {
    chain = [{ message: detail.messages[i], children: chain }]
  }
  return {
    uuid: detail.uuid,
    root_messages: chain,
    active_path: detail.messages.map((m) => m.uuid),
  }
}

/**
 * Wrap any Playwright navigation action (`page.reload`, `page.goto`,
 * etc.) so it tolerates Tailscale-induced `net::ERR_NETWORK_CHANGED`
 * from Chromium. macOS flips the routing table when Tailscale
 * re-associates, WiFi roams, or a VPN reconnects; a navigation that
 * happens to land in that millisecond window dies with the network-
 * changed error even though the localhost dev server is still up.
 * Retrying within a few hundred milliseconds always wins.
 *
 * Two failure surfaces, both handled:
 *
 *  1. The action itself rejects with the error in its message
 *     (`page.reload()` / `page.goto()` fails because the main document
 *     request died). Caught in the catch block.
 *
 *  2. The action resolves (main document loaded fine), but one or more
 *     subresources — JS chunks, CSS, API calls fired during React
 *     mount — failed mid-navigation with the same error class. The
 *     half-loaded page never reaches a usable DOM state, so downstream
 *     assertions time out. Detected via `page.on('requestfailed')`
 *     filtered to ERR_NETWORK_CHANGED; treated as a transient retry
 *     trigger. This case shipped as the 2026-06-04 fix for
 *     `settings.spec.ts` flakes (PLANS/2026.06.04-e2e-console-gate-
 *     failures-and-fix-plan.md).
 *
 * Catches that specific error class only — any other failure (real
 * test bug, server down, navigation timeout, mocked 404) propagates
 * unchanged. The §5.15 console-error guard also allowlists the
 * `Failed to load resource: net::ERR_NETWORK_CHANGED` line that
 * Chromium emits per failed subresource, so the post-retry console
 * stays clean.
 *
 * Use in place of `page.reload()` / `page.goto(...)` for tests that
 * exercise navigation early in setup (before the page has settled),
 * or anywhere a Tailscale-style routing tick has been observed to
 * intercept a navigation. CI without Tailscale will never trip the
 * retry path (subresource detection is a no-op when no failures
 * fire).
 *
 * Usage:
 *   await withNetRetry(page, () => page.reload())
 *   await withNetRetry(page, () => page.goto('/conversations'))
 */
export async function withNetRetry<T>(
  page: Page,
  action: () => Promise<T>,
  maxAttempts = 4,
): Promise<T> {
  let lastError: unknown
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    const subresourceFailures: string[] = []
    const onRequestFailed = (req: Request) => {
      const failure = req.failure()
      if (failure?.errorText.includes('net::ERR_NETWORK_CHANGED')) {
        subresourceFailures.push(req.url())
      }
    }
    page.on('requestfailed', onRequestFailed)
    try {
      const result = await action()
      if (subresourceFailures.length === 0) {
        return result
      }
      // Action resolved (main doc loaded) but one or more subresource
      // loads died mid-navigation. The page is half-loaded; retry the
      // whole action so React can mount against a stable routing table.
      lastError = new Error(
        `net::ERR_NETWORK_CHANGED on ${subresourceFailures.length} ` +
          `subresource(s) during navigation (attempt ${attempt + 1}/${maxAttempts}). ` +
          `First failure: ${subresourceFailures[0]}`,
      )
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err)
      if (!message.includes('net::ERR_NETWORK_CHANGED')) {
        throw err
      }
      lastError = err
    } finally {
      page.off('requestfailed', onRequestFailed)
    }
    // Tiny backoff so the next OS routing tick lands first.
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  throw lastError
}

export const test = base.extend<Fixtures>({
  /**
   * Grant clipboard permissions for every spec so Cmd+C tests pass headless.
   * Override per-test by re-granting different permissions if needed.
   */
  context: async ({ context }, use) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    // eslint-disable-next-line react-hooks/rules-of-hooks -- safe: Playwright fixture API `use(value)`, not React.use(). The eslint plugin pattern-matches on the bare name.
    await use(context)
  },

  mockBackend: async ({ page }, use) => {
    const fn: MockBackendFn = async (opts = {}) => {
      const conversations = opts.conversations ?? []
      const details = opts.details ?? {}
      const trees = opts.trees ?? {}
      const graphs = opts.graphs ?? {}
      const orgs = opts.orgs ?? DEFAULT_ORGS
      const account = opts.account ?? DEFAULT_ACCOUNT
      const config: E2EAppConfig = {
        data_dir: '/tmp',
        home_dir: E2E_HOME_DIR,
        ...(opts.config ?? {}),
      }
      const configStats: AppConfigStats = {
        ...config,
        conversation_count: conversations.length,
      }

      // Per-test mutable preferences state. Deep-copy seed so callers
      // can safely reuse the same object across tests.
      //
      // G1 audit: when `sharedPrefsState` is supplied, the caller owns
      // the map and we wire route handlers to mutate it directly — that
      // lets two different page contexts in the same test see each
      // other's PATCHes. Default path (no sharedPrefsState) is unchanged
      // and remains test-isolated.
      const prefsState: { data: Record<string, unknown> } =
        opts.sharedPrefsState ?? {
          data: JSON.parse(JSON.stringify({ ...E2E_DEFAULT_PREFS, ...(opts.preferences ?? {}) })),
        }

      // -----------------------------------------------------------------
      // Catch-all leakage guard (registered FIRST so LIFO order runs it
      // LAST). Any /api/* request that isn't matched by a more specific
      // default below — or by an extraRoutes/per-test override — falls
      // through to here, gets a noisy 500, and surfaces as a test
      // failure instead of silently leaking to whatever backend is
      // running on :8765. This is the load-bearing safety net for the
      // whole mock-data-conversion plan.
      //
      // The guard is on only after the last route below is registered.
      // An open page sends requests during the registration, and such a
      // request reached the guard before its own route existed: it got a
      // 500 and the console gate failed the test (keyboard-nav-smoke,
      // 2026-10-23). Until then a request goes on to the network, as if
      // mockBackend was not called yet.
      // -----------------------------------------------------------------
      let guardOn = false
      await page.route('**/api/**', (route: Route) => {
        if (!guardOn) return route.fallback()
        const req = route.request()
        console.error(
          `[mockBackend] Unmocked API call leaked through: ${req.method()} ${req.url()}`,
        )
        route.fulfill({
          status: 500,
          contentType: 'application/json',
          body: JSON.stringify({
            error: 'Unmocked API route hit in test',
            method: req.method(),
            url: req.url(),
          }),
        })
      })

      // -----------------------------------------------------------------
      // Watcher health (RootLayout's WatcherMissingBanner consumes this
      // on every page mount). The endpoint shipped after the e2e
      // leakage-guard and the console-error assertion fixtures, so
      // pre-fixture-update specs hit the catch-all 500 and the auto-
      // assertion fired on every test. Default to ``installed: true``
      // so the banner renders nothing — matches the production
      // experience for users who have run ``install-watcher``. Specs
      // that need to assert the banner can override via extraRoutes.
      // -----------------------------------------------------------------
      await page.route('**/api/health/watcher', (route: Route) => {
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({
            installed: true,
            platform: 'darwin',
            install_command: 'uv run claude-explorer install-watcher',
            docs_url: '',
          }),
        })
      })

      // -----------------------------------------------------------------
      // Config
      // -----------------------------------------------------------------
      await page.route('**/api/config', (route: Route) => {
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(config) })
      })

      await page.route('**/api/config/stats', (route: Route) => {
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(configStats) })
      })

      // -----------------------------------------------------------------
      // Orgs
      // -----------------------------------------------------------------
      await page.route('**/api/orgs', (route: Route) => {
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(orgs) })
      })

      // Issue #92: one machine (so no machine chips), export off, nothing to
      // export. The list and the sidebar ask for it on every page mount. A spec
      // that needs other machines routes these itself after mockBackend.
      await page.route('**/api/machines', (route: Route) => {
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ this_machine_id: null, machines: [], shared_archive_dir: null, shared_archive_block: null }),
        })
      })
      await page.route('**/api/machines/export-rules', (route: Route) => {
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ version: 1, mode: 'off', allow: [], deny: [], since: null }),
        })
      })
      await page.route('**/api/machines/export-preview*', (route: Route) => {
        route.fulfill({ contentType: 'application/json', body: JSON.stringify({ files: [], file_count: 0, total_bytes: 0 }) })
      })

      // Signed-in account (sidebar footer; every page mount).
      await page.route('**/api/account', (route: Route) => {
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(account) })
      })

      // -----------------------------------------------------------------
      // Preferences (GET / PATCH / PUT) — stateful echo.
      //
      // The Settings + filter migrations all dual-write here, so a real
      // PATCH must merge into in-memory state and a follow-up GET must
      // reflect prior PATCHes. This is the highest-leakage route post-P3
      // and the single biggest reason this M1 fixture extension exists.
      // -----------------------------------------------------------------
      await page.route('**/api/preferences', (route: Route) => {
        const req = route.request()
        const method = req.method()
        if (method === 'PATCH' || method === 'PUT') {
          let body: { data?: Record<string, unknown> } = {}
          try {
            body = JSON.parse(req.postData() ?? '{}') as { data?: Record<string, unknown> }
          } catch {
            body = {}
          }
          const incoming = body.data ?? {}
          if (method === 'PUT') {
            prefsState.data = { ...incoming }
          } else {
            Object.assign(prefsState.data, incoming)
          }
        }
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ version: 1, data: prefsState.data }),
        })
      })

      // -----------------------------------------------------------------
      // Search — empty SearchResponse envelope by default. Per-test
      // specs that exercise search override via extraRoutes or
      // page.route(). 2026-05-16 (plan §B): the wire format changed
      // from `list[SearchResult]` to a wrapped envelope with
      // truncation disclosure (backend.models.SearchResponse).
      // -----------------------------------------------------------------
      await page.route('**/api/search**', (route: Route) => {
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({
            results: [],
            total_messages_matched: 0,
            returned_messages: 0,
            truncated: false,
          }),
        })
      })

      // -----------------------------------------------------------------
      // Claude Code image cache — 404 by default. Specs that need a real
      // image (or a 200 retry path) install their own page.route().
      // -----------------------------------------------------------------
      await page.route('**/api/cc-image**', (route: Route) => {
        route.fulfill({
          status: 404,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'no cache' }),
        })
      })

      // -----------------------------------------------------------------
      // Bookmarks — list + CRUD echo.
      // -----------------------------------------------------------------
      await page.route('**/api/bookmarks', (route: Route) => {
        const req = route.request()
        if (req.method() === 'POST') {
          let body: Record<string, unknown> = {}
          try {
            body = JSON.parse(req.postData() ?? '{}') as Record<string, unknown>
          } catch {
            body = {}
          }
          const created = {
            id: `bk-${Math.random().toString(36).slice(2, 10)}`,
            created_at: new Date().toISOString(),
            ...body,
          }
          route.fulfill({
            status: 201,
            contentType: 'application/json',
            body: JSON.stringify(created),
          })
          return
        }
        // GET (list) → unwrapped envelope shape: src/lib/api.ts:listBookmarks
        // reads `body.bookmarks`, so the envelope must be present.
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ bookmarks: [] }),
        })
      })

      await page.route('**/api/bookmarks/*', (route: Route) => {
        const req = route.request()
        const url = req.url()
        const id = url.split('/').pop()?.split('?')[0] ?? ''
        if (req.method() === 'DELETE') {
          route.fulfill({ status: 204, body: '' })
          return
        }
        if (req.method() === 'PATCH') {
          let body: Record<string, unknown> = {}
          try {
            body = JSON.parse(req.postData() ?? '{}') as Record<string, unknown>
          } catch {
            body = {}
          }
          route.fulfill({
            status: 200,
            contentType: 'application/json',
            body: JSON.stringify({
              id,
              conversation_uuid: '',
              message_uuid: '',
              created_at: new Date().toISOString(),
              ...body,
            }),
          })
          return
        }
        route.fulfill({ status: 404, contentType: 'application/json', body: '{}' })
      })

      // -----------------------------------------------------------------
      // Desktop file proxy: /api/{org_id}/files/{file_uuid}/{thumbnail|preview}
      // The single-segment `*` glob safely matches UUID org ids.
      // -----------------------------------------------------------------
      await page.route('**/api/*/files/**', (route: Route) => {
        route.fulfill({
          status: 404,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'not cached' }),
        })
      })

      // -----------------------------------------------------------------
      // Post-P4c local attachments cache: /api/attachments/{conv}/{file}/{variant}
      // -----------------------------------------------------------------
      await page.route('**/api/attachments/**', (route: Route) => {
        route.fulfill({
          status: 404,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'not cached' }),
        })
      })

      // -----------------------------------------------------------------
      // Fetch pipeline routes
      // -----------------------------------------------------------------
      await page.route('**/api/fetch/status', (route: Route) => {
        route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({
            has_credentials: false,
            credentials_path: '/tmp/credentials.json',
            output_dir: '/tmp/conversations',
            existing_count: 0,
            credentials_age_days: null,
          }),
        })
      })

      // SSE streams — emit a minimal start+complete frame and signal a
      // huge `retry:` interval so the browser's native EventSource does
      // NOT auto-reconnect after the body closes (default 3s reconnect
      // would loop forever).
      const sseBody =
        'retry: 999999\n' +
        'event: start\ndata: {}\n\n' +
        'event: complete\ndata: {}\n\n'

      const fulfillSse = (route: Route) => {
        route.fulfill({
          status: 200,
          contentType: 'text/event-stream',
          headers: { 'cache-control': 'no-cache' },
          body: sseBody,
        })
      }
      await page.route('**/api/fetch/start**', fulfillSse)
      await page.route('**/api/fetch/refresh**', fulfillSse)

      await page.route('**/api/fetch/conversation/*', (route: Route) => {
        const url = route.request().url()
        const uuid = url.split('/').pop()?.split('?')[0] ?? ''
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ uuid, status: 'fetched', name: 'Mock' }),
        })
      })

      // -----------------------------------------------------------------
      // Conversations list/detail/tree (existing behavior)
      // -----------------------------------------------------------------
      await page.route('**/api/conversations**', (route: Route) => {
        const url = route.request().url()
        // Detail tree: /api/conversations/<uuid>/tree
        const treeMatch = url.match(/\/api\/conversations\/([^/?]+)\/tree/)
        if (treeMatch) {
          const uuid = treeMatch[1]
          const tree = trees[uuid] ?? (details[uuid] ? synthesizeTree(details[uuid]) : { uuid, root_messages: [], active_path: [] })
          route.fulfill({ contentType: 'application/json', body: JSON.stringify(tree) })
          return
        }
        // Subagent graph (issue #46): /api/conversations/<uuid>/subagents[?resolve=]
        const graphMatch = url.match(/\/api\/conversations\/([^/?]+)\/subagents(?:\?|$)/)
        if (graphMatch) {
          const uuid = graphMatch[1]
          const graph = graphs[uuid] ?? { session_uuid: uuid, source: 'CLAUDE_CODE', agents: [], workflows: [], edges: [], diagnostics: [] }
          route.fulfill({ contentType: 'application/json', body: JSON.stringify(graph) })
          return
        }
        // Detail: /api/conversations/<uuid>
        const detailMatch = url.match(/\/api\/conversations\/([^/?]+)(?:\?|$)/)
        if (detailMatch) {
          const uuid = detailMatch[1]
          const detail = details[uuid]
          if (detail) {
            route.fulfill({ contentType: 'application/json', body: JSON.stringify(detail) })
          } else {
            route.fulfill({ status: 404, contentType: 'application/json', body: JSON.stringify({ detail: 'not found' }) })
          }
          return
        }
        // List: /api/conversations(?...)
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(conversations) })
      })

      // -----------------------------------------------------------------
      // Export endpoints — empty octet-stream by default. Registered
      // AFTER the conversations handler so LIFO favors the export
      // matcher for /api/conversations/<uuid>/export/* paths.
      // -----------------------------------------------------------------
      const fulfillEmptyOctet = (route: Route) => {
        route.fulfill({
          status: 200,
          contentType: 'application/octet-stream',
          body: '',
        })
      }
      await page.route('**/api/conversations/*/export/**', fulfillEmptyOctet)
      await page.route('**/api/export/**', fulfillEmptyOctet)

      // Per-test overrides go LAST so LIFO grants them top priority.
      if (opts.extraRoutes) {
        await opts.extraRoutes(page)
      }
      guardOn = true
    }
    // eslint-disable-next-line react-hooks/rules-of-hooks -- safe: Playwright fixture API `use(value)`, not React.use(). The eslint plugin pattern-matches on the bare name.
    await use(fn)
  },

  /**
   * AUTO-FIXTURE (runs for every test): capture browser console errors
   * and warnings + uncaught page errors throughout the test, then assert
   * empty at teardown (modulo PROJECT_CONSOLE_ALLOWLIST + any per-test
   * additions to `consoleAssertions.allowlist`).
   *
   * Codified in TESTING.md §5.15. Caught by the 2026-05-24 settings
   * flash-and-disappear regression — that bug shipped past my e2e because
   * I asserted DOM state but never console state. The user found it on
   * first manual test.
   *
   * Failure modes this catches:
   *   - Uncaught promise rejections (e.g. setIncludeCompactInExports
   *     racing with a destroyed component)
   *   - React lifecycle warnings (missing key, missing aria-describedby
   *     on Dialog, useEffect dep drift)
   *   - Network errors that the UI silently swallows (e.g. failed
   *     prefs PATCH that the user doesn't see but the dev tools do)
   *
   * Per-test opt-out: a test that legitimately needs a noisy console can
   * push a regex into `consoleAssertions.allowlist`:
   *
   *     test('legacy noisy thing', async ({ page, consoleAssertions }) => {
   *       consoleAssertions.allowlist.push(/known third-party warning/)
   *       // ... rest of test
   *     })
   *
   * The push is scoped to that test (allowlist array is fresh per test).
   */
  /**
   * Auto fixture: no spec reaches the real ``/api/account``. The sidebar
   * asks for the signed-in account on every page mount, and the backend
   * answers by calling claude.ai with the session key on disk. CI starts the
   * backend with CLAUDE_EXPLORER_DISABLE_ACCOUNT_LOOKUP=1, but a local run
   * reuses a developer's running server, which would send their real key
   * (PR #6 review, 2026-10-19). Routes registered later win in Playwright,
   * so ``mockBackend`` and a spec's own ``/api/account`` route still apply.
   */
  stubAccountLookup: [
    async ({ page }, use) => {
      await page.route('**/api/account', (route: Route) => {
        route.fulfill({ contentType: 'application/json', body: JSON.stringify(DEFAULT_ACCOUNT) })
      })
      await use(undefined)
    },
    { auto: true },
  ],

  consoleAssertions: [
    async ({ page }, use) => {
      const capture: ConsoleCapture = {
        errors: [],
        warnings: [],
        allowlist: [...PROJECT_CONSOLE_ALLOWLIST],
      }
      const isAllowed = (text: string) =>
        capture.allowlist.some((rx) => rx.test(text))
      page.on('pageerror', (e: Error) => {
        const msg = `pageerror: ${e.message}`
        if (!isAllowed(msg)) capture.errors.push(msg)
      })
      page.on('console', (m) => {
        const text = m.text()
        if (isAllowed(text)) return
        const type = m.type()
        if (type === 'error') capture.errors.push(text)
        else if (type === 'warning') capture.warnings.push(text)
      })
      await use(capture)
      // Assert AFTER the test body completes. Both arrays empty → test
      // truly passed. Either populated → test was misleading-green per
      // §5.15.
      if (capture.errors.length > 0) {
        throw new Error(
          `Console errors during test (see TESTING.md §5.15):\n  ` +
            capture.errors.join('\n  '),
        )
      }
      if (capture.warnings.length > 0) {
        throw new Error(
          `Console warnings during test (see TESTING.md §5.15):\n  ` +
            capture.warnings.join('\n  '),
        )
      }
    },
    { auto: true },
  ],
})

/**
 * Wait until the keyboard shortcuts listen, in `mode`.
 *
 * The keydown listener attaches in a useEffect, after React's first
 * commit, so a key pressed right after `page.goto` can come before it.
 * useKeyboardShortcuts sets `<html data-keyboard-shortcuts="vim|emacs">`
 * when the listener is on. Earned 2026-10-24: "Vim Mode › / focuses
 * search" failed in CI because `/` came too early.
 */
export async function waitForKeyboardShortcuts(page: Page, mode: 'vim' | 'emacs'): Promise<void> {
  await expect(page.locator(`html[data-keyboard-shortcuts="${mode}"]`)).toHaveCount(1)
}

/**
 * Wait until the conversation stream has stopped moving: no scroll
 * correction is pending (`data-scroll-settling`, set by
 * scrollBubbleIntoView) and `scrollTop` was the same for 3 animation
 * frames in a row. A smooth scroll changes `scrollTop` every frame, and a
 * pending correction keeps the attribute set, so this ends when the page
 * has really settled. It counts frames, not milliseconds (2026-10-24:
 * the scroll specs slept 300-1500 ms instead).
 */
export async function waitForScrollQuiet(page: Page): Promise<void> {
  const quiet = await page.evaluate(
    () =>
      new Promise<boolean>((resolve) => {
        const stream = document.querySelector('[data-testid="message-stream"]') as HTMLElement | null
        if (!stream) return resolve(true)
        let last = stream.scrollTop
        let still = 0
        let frames = 0
        const tick = () => {
          frames += 1
          const now = stream.scrollTop
          still = now === last && !stream.hasAttribute('data-scroll-settling') ? still + 1 : 0
          last = now
          if (still >= 3) return resolve(true)
          if (frames > 1200) return resolve(false)
          requestAnimationFrame(tick)
        }
        requestAnimationFrame(tick)
      }),
  )
  expect(quiet, 'the message stream kept scrolling').toBe(true)
}

/**
 * Record, inside the page, every URL that history gets (pushState,
 * replaceState, popstate). A navigation can be undone within a
 * millisecond; checking page.url() once afterwards could miss the bounce.
 * Install before `page.goto`. Read with `historyRecord(page)`.
 */
export async function recordHistory(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __history: string[] }
    w.__history = [location.href]
    for (const name of ['pushState', 'replaceState'] as const) {
      const real = history[name].bind(history)
      history[name] = ((...args: Parameters<History['pushState']>) => {
        real(...args)
        w.__history.push(location.href)
      }) as History['pushState']
    }
    addEventListener('popstate', () => w.__history.push(location.href))
  })
}

export async function historyRecord(page: Page): Promise<string[]> {
  return page.evaluate(() => [...(window as unknown as { __history: string[] }).__history])
}

/**
 * Wait until the browser has drawn `count` more frames. Work that the
 * current frame scheduled (ResizeObserver callbacks, React's passive
 * effects) has run by then. An order of events, not a delay.
 */
export async function nextFrames(page: Page, count = 2): Promise<void> {
  await page.evaluate(
    (n) =>
      new Promise<void>((resolve) => {
        const step = (left: number) => (left === 0 ? resolve() : requestAnimationFrame(() => step(left - 1)))
        step(n)
      }),
    count,
  )
}

/**
 * Record, inside the page, every URL that history gets and every text of
 * the "Match N of M" live region. A bounce can last a few milliseconds and
 * need not change the URL; sampling page.url() from the test every 25 ms
 * could miss it (2026-10-24).
 */
export async function recordJumps(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __urls: string[]; __live: string[] }
    w.__urls = []
    w.__live = []
    for (const name of ['pushState', 'replaceState'] as const) {
      const real = history[name].bind(history)
      history[name] = ((...args: Parameters<History['pushState']>) => {
        real(...args)
        w.__urls.push(location.href)
      }) as History['pushState']
    }
    addEventListener('popstate', () => w.__urls.push(location.href))
    new MutationObserver(() => {
      const text = document.querySelector('[data-testid="search-match-aria-live"]')?.textContent?.trim() ?? ''
      if (text && w.__live[w.__live.length - 1] !== text) w.__live.push(text)
    }).observe(document, { childList: true, subtree: true, characterData: true })
  })
}

export async function jumps(page: Page): Promise<{ urls: string[]; live: string[] }> {
  return page.evaluate(() => {
    const w = window as unknown as { __urls: string[]; __live: string[] }
    return { urls: [...w.__urls], live: [...w.__live] }
  })
}

export async function clearJumps(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __urls: string[]; __live: string[] }
    w.__urls.length = 0
    w.__live.length = 0
  })
}

/** Once `target` showed in the live region, no other match text followed it. */
export function expectNoRevert(live: string[], target: RegExp) {
  const first = live.findIndex((t) => target.test(t))
  expect(first, `the live region never showed ${target}: ${JSON.stringify(live)}`).toBeGreaterThan(-1)
  const after = live.slice(first).filter((t) => /Match\s+\d+/i.test(t))
  expect(after.every((t) => target.test(t)), `the live region went back: ${JSON.stringify(live)}`).toBe(true)
}

/**
 * Record whether the backend-connection dialog ever appears.
 *
 * Install before `page.goto`. A MutationObserver sees every appearance,
 * also one that lasts a few milliseconds; a loop that samples the DOM
 * every 200 ms could miss it (connection-status-reload.spec.ts,
 * 2026-10-24). Read the result with `connectionDialogSeen(page)`.
 */
export async function watchConnectionDialog(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __connectionDialogSeen?: string[] }
    w.__connectionDialogSeen = []
    const look = () => {
      for (const dialog of document.querySelectorAll('[role="dialog"]')) {
        const text = dialog.textContent ?? ''
        if (/Backend|Connection Failed|Attempt \d+ of \d+/.test(text) && !w.__connectionDialogSeen!.includes(text)) {
          w.__connectionDialogSeen!.push(text)
        }
      }
    }
    new MutationObserver(look).observe(document, { childList: true, subtree: true, characterData: true })
  })
}

export async function connectionDialogSeen(page: Page): Promise<string[]> {
  return page.evaluate(
    () => (window as unknown as { __connectionDialogSeen?: string[] }).__connectionDialogSeen ?? [],
  )
}

/**
 * Record, in the page, every PATCH or PUT to /api/preferences when `fetch`
 * is called (not when the request reaches a route, which comes later).
 * Install before `page.goto`; each new document starts a new record.
 * Read it with `preferencePatchesSent(page)`.
 */
export async function recordPreferencePatches(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const w = window as unknown as { __prefPatches: unknown[] }
    w.__prefPatches = []
    const realFetch = window.fetch.bind(window)
    window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      const method = (init?.method ?? 'GET').toUpperCase()
      if (url.includes('/api/preferences') && (method === 'PATCH' || method === 'PUT')) {
        try {
          w.__prefPatches.push(JSON.parse(String(init?.body ?? '{}')))
        } catch {
          w.__prefPatches.push(init?.body ?? null)
        }
      }
      return realFetch(input, init)
    }
  })
}

export async function preferencePatchesSent(page: Page): Promise<Array<{ data?: Record<string, unknown> }>> {
  return page.evaluate(() => (window as unknown as { __prefPatches: unknown[] }).__prefPatches) as Promise<
    Array<{ data?: Record<string, unknown> }>
  >
}

export { expect }
export type { Page, Route } from '@playwright/test'
export const PRIMARY_ORG = PRIMARY_ORG_ID
