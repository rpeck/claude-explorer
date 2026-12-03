/**
 * 46 P1-15: the ONE place that names the shared list view's API.
 *
 * The tests call these adapters, never the modules, so an API change edits
 * this file only.
 *
 * The API (plan §3 P1-15, §9 H6, U-c):
 *   - `@/lib/conversationListView` exports
 *       visibleConversations(conversations, VisibleParams): ConversationListItem[]
 *       orderedConversations(visible, folders | null): ConversationListItem[]
 *     `visibleConversations` applies every local sidebar filter and nothing
 *     else: no pin, no exception for the open conversation. Source,
 *     workspace, "Empty", and "Archived" are parameters of the
 *     `/api/conversations` query (`listQueryFilters`), so the server applies
 *     them, and the shell tests cover them.
 *     `orderedConversations` gives the display order before the sidebar's
 *     folder collapse: starred first when flat, folder by folder when grouped.
 *   - `@/hooks/useConversationListView` exports useConversationListView(),
 *     the shared view (`rows` = the visible rows) inside RootLayout's provider.
 */
import {
  buildFolders,
  nameFolderOf,
  orderedConversations,
  pathFolderOf,
  visibleConversations,
  type ProjectKey,
} from '@/lib/conversationListView'
import { useConversationListView } from '@/hooks/useConversationListView'
import type { FilterMode, FiltersState } from '@/lib/filterEngine'
import type { ConversationListItem, SortField, SortOrder } from '@/lib/types'

/** The sidebar's local filter inputs. */
export interface ListFilters {
  /** `?project=` or `/projects/<slug>`: a project_name, any case. */
  project: string
  /** `?path=`: one exact project_path. */
  path: string
  /** The "Last:" window in hours; null = "Forever". */
  recentHours: number | null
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
  search: '',
  title: '',
  titleMode: 'glob',
  filtersState: NO_NAMED_FILTER,
}

const ids = (rows: ConversationListItem[]) => rows.map((c) => c.uuid)

/** visibleConversations' row ids, in its order. */
export function visibleIds(convs: ConversationListItem[], filters: Partial<ListFilters>, now: number): string[] {
  return ids(visibleConversations(convs, { ...NO_FILTERS, ...filters, now }))
}

/** The raw call, for a test that passes an extra field (the pin, the open row). */
export function visibleIdsRaw(convs: ConversationListItem[], filters: ListFilters & Record<string, unknown>, now: number): string[] {
  return ids(visibleConversations(convs, { ...filters, now }))
}

/** orderedConversations' row ids, with the sidebar's folders when it groups. */
export function orderedIds(visible: ConversationListItem[], opts: OrderOptions): string[] {
  const folderOf = opts.projectKey === 'path' ? pathFolderOf(opts.inventory, opts.homeDir) : nameFolderOf
  const folders = opts.grouped ? buildFolders(visible, opts.sortField, opts.sortOrder, folderOf) : null
  return ids(orderedConversations(visible, folders))
}

/** The shared view's visible rows, as a consumer inside RootLayout reads them. */
export async function loadHook(): Promise<() => { conversations?: ConversationListItem[] }> {
  return () => ({ conversations: useConversationListView()?.rows })
}
