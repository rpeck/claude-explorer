/**
 * The one list view of the app: the rows the Conversation List shows, from
 * the sidebar's filters. RootLayout mounts ConversationListViewProvider once,
 * so the sidebar list and the Activity page read the same rows from one
 * query and one clock (plan 2026.11.29 P1-15, U-c).
 *
 * The provider also holds the sidebar's typed title search (H6). It takes
 * `children`, so a keystroke re-renders only the components that read the
 * search or the view, not RootLayout or the routed page (the typing-lag
 * postmortem, invariants 1 and 2).
 */
import { createContext, createElement, use, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useConfig, useConversations } from '@/hooks/useConversations'
import { useNow } from '@/hooks/useNow'
import { useUrlFilters } from '@/hooks/useUrlFilters'
import { useFilters } from '@/contexts/FilterContext'
import { useSettings } from '@/contexts/SettingsContext'
import { useSourceFilter } from '@/contexts/SourceFilterContext'
import {
  buildFolders,
  groupingApplies,
  listQueryFilters,
  nameFolderOf,
  orderedConversations,
  pathFolderOf,
  visibleConversations,
  type Folder,
  type ProjectKey,
} from '@/lib/conversationListView'
import type { FilterMode } from '@/lib/filterEngine'
import type { ConversationListItem, SortField, SortOrder, SourceFilter } from '@/lib/types'

/** Everything that decides the list's rows and their order. */
export interface ListViewParams {
  searchQuery?: string
  sourceFilter?: SourceFilter
  includePhantom?: boolean
  showArchived?: boolean
  organizationId?: string | null
  sortField: SortField
  sortOrder: SortOrder
  groupByProject: boolean
  projectSlug?: string
  projectPath?: string
  /** The "Last:" window in hours; null = "Forever". */
  recentHours: number | null
  projectKey: ProjectKey
  homeDir?: string
  titleFilter?: string
  titleFilterMode: FilterMode
}

export interface ConversationListView {
  params: ListViewParams
  /** The loaded list (the server's filters only), before every local filter. */
  inventory: ConversationListItem[] | undefined
  /** The visible rows (visibleConversations), in the server's order. */
  rows: ConversationListItem[] | undefined
  /** The folders when the list groups, else null. */
  folders: Folder[] | null
  /** The visible rows in display order (orderedConversations). */
  ordered: ConversationListItem[] | undefined
  isLoading: boolean
  error: unknown
}

/** Compute a list view. Prefer the shared one (useConversationListView). */
export function useListViewOf(params: ListViewParams): ConversationListView {
  const { searchQuery, sourceFilter, sortField, sortOrder, recentHours, projectKey, homeDir } = params
  // One query without the typed search: one cache entry for every keystroke.
  const { data: inventory, isLoading, error } = useConversations(
    listQueryFilters({
      sourceFilter,
      includePhantom: params.includePhantom,
      showArchived: params.showArchived,
      organizationId: params.organizationId,
      sortField,
      sortOrder,
    }),
  )
  const { filtersState } = useFilters()
  const now = useNow(recentHours != null)

  const rows = useMemo(
    () =>
      inventory &&
      visibleConversations(inventory, {
        search: searchQuery,
        project: params.projectSlug,
        path: params.projectPath,
        recentHours,
        now,
        title: params.titleFilter,
        titleMode: params.titleFilterMode,
        filtersState,
      }),
    [inventory, searchQuery, params.projectSlug, params.projectPath, recentHours, now, params.titleFilter, params.titleFilterMode, filtersState],
  )

  // The list groups only where the checkbox shows (Sidebar): a hidden
  // checkbox must not keep the list grouped under Desktop or Cowork.
  const grouped = groupingApplies(params.groupByProject, sourceFilter)
  const folders = useMemo(() => {
    if (!grouped || !rows) return null
    // Folder labels come from the inventory, so a filter does not rename them.
    const folderOf = projectKey === 'path' ? pathFolderOf(inventory ?? rows, homeDir) : nameFolderOf
    return buildFolders(rows, sortField, sortOrder, folderOf)
  }, [grouped, rows, sortField, sortOrder, projectKey, inventory, homeDir])
  const ordered = useMemo(() => rows && orderedConversations(rows, folders), [rows, folders])

  return useMemo(
    () => ({ params, inventory, rows, folders, ordered, isLoading, error }),
    [params, inventory, rows, folders, ordered, isLoading, error],
  )
}

export interface ListSearch {
  searchQuery: string
  setSearchQuery: (q: string) => void
}

const ViewContext = createContext<ConversationListView | null>(null)
const SearchContext = createContext<ListSearch | null>(null)

/** The shared list view, or null outside a ConversationListViewProvider. */
export function useConversationListView(): ConversationListView | null {
  return use(ViewContext)
}

/** The sidebar's typed title search. */
export function useListSearch(): ListSearch {
  const ctx = use(SearchContext)
  if (!ctx) throw new Error('useListSearch must be used within a ConversationListViewProvider')
  return ctx
}

/**
 * Mounts the shared list view. A nested provider uses the outer one, so the
 * Sidebar can mount one for itself (unit tests render it without RootLayout)
 * and still share RootLayout's in the app.
 */
export function ConversationListViewProvider({ children }: { children: ReactNode }) {
  const outer = use(ViewContext)
  if (outer) return children
  return createElement(ListViewRoot, null, children)
}

function ListViewRoot({ children }: { children: ReactNode }) {
  const urlFilters = useUrlFilters()
  const [searchQuery, setSearchQuery] = useState(urlFilters.q)
  // Keep the search synced with the URL so deep-links and back/forward both work.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- moved from Sidebar: the typed search is local state that a `?q=` change resets; one render per URL change, no cascade.
    setSearchQuery(urlFilters.q)
  }, [urlFilters.q])

  const {
    showPhantomSessions,
    showArchivedSessions,
    sortField,
    sortOrder,
    groupByProject,
    listRecentOnly,
    listRecentHours,
    listProjectKey,
  } = useSettings()
  const { sourceFilter, organizationId } = useSourceFilter()
  // The home folder makes folder tooltips read as ~/...
  const { data: appConfig } = useConfig()
  const homeDir = appConfig?.home_dir

  const params = useMemo<ListViewParams>(
    () => ({
      searchQuery,
      sourceFilter,
      includePhantom: showPhantomSessions,
      showArchived: showArchivedSessions,
      organizationId,
      sortField,
      sortOrder,
      groupByProject,
      projectSlug: urlFilters.project || undefined,
      projectPath: urlFilters.path || undefined,
      recentHours: listRecentOnly ? listRecentHours : null,
      projectKey: listProjectKey,
      homeDir,
      titleFilter: urlFilters.title || undefined,
      titleFilterMode: urlFilters.filterMode,
    }),
    [
      searchQuery,
      sourceFilter,
      showPhantomSessions,
      showArchivedSessions,
      organizationId,
      sortField,
      sortOrder,
      groupByProject,
      urlFilters.project,
      urlFilters.path,
      listRecentOnly,
      listRecentHours,
      listProjectKey,
      homeDir,
      urlFilters.title,
      urlFilters.filterMode,
    ],
  )
  const view = useListViewOf(params)
  const search = useMemo(() => ({ searchQuery, setSearchQuery }), [searchQuery])
  return createElement(
    SearchContext.Provider,
    { value: search },
    createElement(ViewContext.Provider, { value: view }, children),
  )
}
