import { computed, onBeforeUnmount, ref, watch } from 'vue'

import type {
  ActivityListFilters,
  ActivitySortBy,
  ActivitySortOrder,
} from '@/features/activities/services/activities'
import type { GearType } from '@/features/gears/types'
import type { SearchScope } from '@/features/search/types'

import { useListPagination } from '@/composables/useListPagination'
import { useUserActivitiesQuery } from '@/features/activities/composables/useActivities'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import { useRecordsPerPage } from '@/features/config/composables/useRecordsPerPage'
import { useGearSearchQuery } from '@/features/gears/composables/useGears'
import { useUserSearchQuery } from '@/features/users/composables/usePublicUser'
import { MIN_USER_SEARCH_LENGTH } from '@/features/users/services/publicUsers'
import {
  ALL_ACTIVITY_CATEGORIES,
  ALL_GEAR_TYPES,
  activityTypesInCategory,
  filterGearsByType,
} from '@/features/search/utils/filters'

/** Keystroke-to-request delay, matching the gears/users search inputs. */
const SEARCH_DEBOUNCE_MS = 400

/**
 * Orchestrates the global search view: the active scope, the debounced search
 * term, and the three per-scope "contains" queries. The activity search is a
 * page of the viewer's own activity list, so its category, date range, sort and
 * paging are applied by the server across every match. Only the active scope's
 * query ever fires — the debounced term is fed to the active scope and an empty
 * string to the others, so the inactive queries stay disabled (one request per
 * search, not three). Switching scope re-runs the current term against the new
 * scope automatically.
 *
 * @returns Reactive state and helpers for the search view.
 */
export function useSearch() {
  const scope = ref<SearchScope>('users')
  const searchTerm = ref('')
  const debouncedSearch = ref('')

  // Debounce the search box so typing doesn't fire a request per keystroke.
  let searchTimer: ReturnType<typeof setTimeout> | undefined
  watch(searchTerm, (value) => {
    if (searchTimer) {
      clearTimeout(searchTimer)
    }
    searchTimer = setTimeout(() => {
      debouncedSearch.value = value
    }, SEARCH_DEBOUNCE_MS)
  })
  onBeforeUnmount(() => {
    if (searchTimer) {
      clearTimeout(searchTimer)
    }
  })

  // Feed the debounced term only to the active scope; the others get an empty
  // string, which keeps their queries disabled (term length 0).
  const userTerm = computed(() => (scope.value === 'users' ? debouncedSearch.value : ''))
  const activityTerm = computed(() => (scope.value === 'activities' ? debouncedSearch.value : ''))
  const gearTerm = computed(() => (scope.value === 'gears' ? debouncedSearch.value : ''))

  const userQuery = useUserSearchQuery(userTerm)
  const gearQuery = useGearSearchQuery(gearTerm)

  // Activity filters, sort and page, sent to the server with the term.
  const activityCategory = ref<string>(ALL_ACTIVITY_CATEGORIES)
  const activityStartDate = ref('')
  const activityEndDate = ref('')
  const activitySortBy = ref<ActivitySortBy>('start_time')
  const activitySortOrder = ref<ActivitySortOrder>('desc')
  const activityPage = ref(1)
  const activityFilters = computed<ActivityListFilters>(() => ({
    types: activityTypesInCategory(activityCategory.value),
    startDate: activityStartDate.value || null,
    endDate: activityEndDate.value || null,
    nameSearch: activityTerm.value.trim() || null,
  }))

  const { data: currentUser } = useCurrentUser()
  const { recordsPerPage } = useRecordsPerPage()
  // No owner while the term is empty keeps the activity query disabled.
  const activityOwnerId = computed(() =>
    activityFilters.value.nameSearch ? (currentUser.value?.id ?? null) : null,
  )
  const activityQuery = useUserActivitiesQuery(
    activityOwnerId,
    activityPage,
    recordsPerPage,
    activityFilters,
    activitySortBy,
    activitySortOrder,
  )
  const activityTotal = computed(() => activityQuery.data.value?.total ?? 0)
  const { totalPages: activityTotalPages, reset: resetActivityPage } = useListPagination(
    activityPage,
    activityTotal,
    recordsPerPage,
  )
  // Any change to the term, filters or sort changes the result set, so restart at page 1. It runs
  // synchronously, before the query sees the change, so the old page is never requested with it.
  watch([activityFilters, activitySortBy, activitySortOrder], resetActivityPage, { flush: 'sync' })

  // The gear-type filter applies to the gear results, which hold every match.
  const gearTypeFilter = ref<GearType | typeof ALL_GEAR_TYPES>(ALL_GEAR_TYPES)

  // Each scope's filters are cleared whenever the scope changes.
  watch(scope, () => {
    activityCategory.value = ALL_ACTIVITY_CATEGORIES
    activityStartDate.value = ''
    activityEndDate.value = ''
    activitySortBy.value = 'start_time'
    activitySortOrder.value = 'desc'
    gearTypeFilter.value = ALL_GEAR_TYPES
  })

  const userResults = computed(() => userQuery.data.value ?? [])
  const activityResults = computed(() => activityQuery.data.value?.records ?? [])
  const gearResults = computed(() =>
    filterGearsByType(gearQuery.data.value ?? [], gearTypeFilter.value),
  )

  /**
   * Whether a (debounced) search is currently in flight or showing results. A user
   * term shorter than the server's minimum never runs, so it stays in the idle state.
   */
  const isSearching = computed(() => {
    const length = debouncedSearch.value.trim().length
    return scope.value === 'users' ? length >= MIN_USER_SEARCH_LENGTH : length > 0
  })

  // Each derived flag reads only the active scope's query so the disabled
  // queries (which report `pending`) never leak into the UI state.
  const isPending = computed<boolean>(() => {
    if (scope.value === 'activities') {
      return activityQuery.isPending.value
    }
    if (scope.value === 'gears') {
      return gearQuery.isPending.value
    }
    return userQuery.isPending.value
  })
  const isError = computed<boolean>(() => {
    if (scope.value === 'activities') {
      return activityQuery.isError.value
    }
    if (scope.value === 'gears') {
      return gearQuery.isError.value
    }
    return userQuery.isError.value
  })
  const resultCount = computed<number>(() => {
    if (scope.value === 'activities') {
      return activityResults.value.length
    }
    if (scope.value === 'gears') {
      return gearResults.value.length
    }
    return userResults.value.length
  })

  /** True only once a search has run and returned no matches. */
  const isEmpty = computed(
    () => isSearching.value && !isPending.value && !isError.value && resultCount.value === 0,
  )

  /** Clears the search field and immediately exits search mode. */
  function clearSearch(): void {
    if (searchTimer) {
      clearTimeout(searchTimer)
    }
    searchTerm.value = ''
    debouncedSearch.value = ''
  }

  /** Refetches the active scope's query (used by the error-state retry). */
  function refetchActive(): void {
    if (scope.value === 'activities') {
      void activityQuery.refetch()
      return
    }
    if (scope.value === 'gears') {
      void gearQuery.refetch()
      return
    }
    void userQuery.refetch()
  }

  return {
    scope,
    searchTerm,
    debouncedSearch,
    activityCategory,
    activityStartDate,
    activityEndDate,
    activitySortBy,
    activitySortOrder,
    activityPage,
    activityTotal,
    activityTotalPages,
    gearTypeFilter,
    isSearching,
    minUserSearchLength: MIN_USER_SEARCH_LENGTH,
    isPending,
    isError,
    isEmpty,
    userResults,
    activityResults,
    gearResults,
    clearSearch,
    refetchActive,
  }
}
