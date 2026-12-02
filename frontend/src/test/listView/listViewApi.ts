/**
 * 46 P1-15: the ONE place that names the shared list view's API.
 *
 * The tester wrote these tests before the code (plan §12.1), so every name
 * and shape below is an assumption. At the combine, adapt this file only;
 * the tests call the adapters, never the modules.
 *
 * Assumed (plan §3 P1-15, §9 H6, U-c):
 *   - `@/lib/conversationListView` exports
 *       visibleConversations(conversations, filters: ListFilters, now: number): ConversationListItem[]
 *       orderedConversations(visible, opts: OrderOptions): ConversationListItem[]
 *     `visibleConversations` applies every sidebar filter and nothing else:
 *     no pin, no exception for the open conversation.
 *     `orderedConversations` gives the display order before the sidebar's
 *     folder collapse: starred first when flat, folder by folder when grouped.
 *   - `@/hooks/useConversationListView` exports useConversationListView(),
 *     which returns at least `{ conversations }` (the visible rows). RootLayout
 *     mounts whatever provider it needs.
 */
import * as listView from '@/lib/conversationListView'
import type { FilterMode, FiltersState } from '@/lib/filterEngine'
import type { ProjectKey } from '@/lib/conversationListView'
import type { ConversationListItem, SortField, SortOrder, SourceFilter } from '@/lib/types'

export const LIST_VIEW_MODULE = '@/lib/conversationListView'
export const VISIBLE_FN = 'visibleConversations'
export const ORDERED_FN = 'orderedConversations'
export const HOOK_MODULE = '@/hooks/useConversationListView'
export const HOOK_NAME = 'useConversationListView'

/** The sidebar's filter inputs (assumed field names). */
export interface ListFilters {
  /** `?project=` or `/projects/<slug>`: a project_name, any case. */
  project: string
  /** `?path=`: one exact project_path. */
  path: string
  /** The "Last:" window in hours; null = "Forever". */
  recentHours: number | null
  source: SourceFilter
  /** The workspace; null = "All workspaces". */
  organizationId: string | null
  /** The text typed in "Search titles and projects", also when not in the URL. */
  search: string
  /** `?title=` and `?filterMode=`. */
  title: string
  titleMode: FilterMode
  /** The named filter graph, with its active id. */
  filtersState: FiltersState
}

export interface OrderOptions {
  sortField: SortField
  sortOrder: SortOrder
  /** groupingApplies(groupByProject, source). */
  grouped: boolean
  projectKey: ProjectKey
  /** The rows before the title search, for path-mode folder labels. */
  inventory: ConversationListItem[]
  homeDir?: string
}

export const NO_NAMED_FILTER: FiltersState = { nodes: {}, activeId: null }

export const NO_FILTERS: ListFilters = {
  project: '',
  path: '',
  recentHours: null,
  source: 'all',
  organizationId: null,
  search: '',
  title: '',
  titleMode: 'glob',
  filtersState: NO_NAMED_FILTER,
}

type Fn = (...args: unknown[]) => unknown

function exported(name: string): Fn {
  const fn = (listView as unknown as Record<string, unknown>)[name]
  if (typeof fn !== 'function') throw new Error(`46 P1-15: ${LIST_VIEW_MODULE} does not export ${name}`)
  return fn as Fn
}

const ids = (rows: unknown) => (rows as ConversationListItem[]).map((c) => c.uuid)

/** visibleConversations' row ids, in its order. */
export function visibleIds(convs: ConversationListItem[], filters: Partial<ListFilters>, now: number): string[] {
  return ids(exported(VISIBLE_FN)(convs, { ...NO_FILTERS, ...filters }, now))
}

/** The raw call, for a test that passes an extra field (the pin). */
export function visibleIdsRaw(convs: ConversationListItem[], filters: object, now: number): string[] {
  return ids(exported(VISIBLE_FN)(convs, filters, now))
}

/** orderedConversations' row ids. */
export function orderedIds(visible: ConversationListItem[], opts: OrderOptions): string[] {
  return ids(exported(ORDERED_FN)(visible, opts))
}

// Vite resolves the glob when it loads this file: {} until the module exists.
const HOOK_GLOB = import.meta.glob('/src/hooks/useConversationListView.ts')

/** The hook, loaded at run time: the module does not exist before P1-15. */
export async function loadHook(): Promise<() => { conversations?: ConversationListItem[] }> {
  const load = Object.values(HOOK_GLOB)[0]
  if (!load) throw new Error(`46 P1-15: ${HOOK_MODULE} does not exist`)
  const hook = ((await load()) as Record<string, unknown>)[HOOK_NAME]
  if (typeof hook !== 'function') throw new Error(`46 P1-15: ${HOOK_MODULE} does not export ${HOOK_NAME}`)
  return hook as () => { conversations?: ConversationListItem[] }
}
