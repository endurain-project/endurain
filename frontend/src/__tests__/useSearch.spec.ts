import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ActivitiesPage } from '@/features/activities/types'

import { fetchUserActivitiesPage } from '@/features/activities/services/activities'
import { useSearch } from '@/features/search/composables/useSearch'
import { userUuid } from './fixtures/activity'

vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  fetchUserActivitiesPage: vi.fn<() => Promise<ActivitiesPage>>(),
}))

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ id: userUuid(7) }) }),
}))

vi.mock('@/features/config/composables/useRecordsPerPage', () => ({
  useRecordsPerPage: () => ({ recordsPerPage: ref(25) }),
}))

vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))

vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

/** The debounce of the search box, past which the typed term is searched. */
const DEBOUNCE_MS = 400

let wrapper: ReturnType<typeof mount> | undefined

beforeEach(() => {
  vi.useFakeTimers()
  vi.mocked(fetchUserActivitiesPage).mockResolvedValue({ records: [], total: 60 })
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
  vi.clearAllMocks()
})

/** Mounts a component running the search, in the activities scope, and returns its state. */
function mountSearch(): ReturnType<typeof useSearch> {
  let search: ReturnType<typeof useSearch> | undefined
  wrapper = mount(
    defineComponent({
      setup() {
        search = useSearch()
        search.scope.value = 'activities'
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient: new QueryClient() }]] } },
  )
  if (!search) throw new Error('useSearch did not run')
  return search
}

/** Types a term into the search box and lets the debounce and the request settle. */
async function typeTerm(search: ReturnType<typeof useSearch>, term: string): Promise<void> {
  search.searchTerm.value = term
  await vi.advanceTimersByTimeAsync(DEBOUNCE_MS)
  await flushPromises()
}

describe('useSearch activities', () => {
  it('sends no request while the search box is empty, whatever the filters', async () => {
    const search = mountSearch()
    search.activityCategory.value = 'multisport'
    search.activityStartDate.value = '2026-01-01'
    await flushPromises()

    expect(fetchUserActivitiesPage).not.toHaveBeenCalled()
  })

  it('sends the term, the category as its types, the date range and the sort to the server', async () => {
    const search = mountSearch()
    search.activityCategory.value = 'multisport'
    search.activityStartDate.value = '2026-01-01'
    search.activityEndDate.value = '2026-06-30'
    search.activitySortBy.value = 'distance'
    search.activitySortOrder.value = 'asc'
    await typeTerm(search, ' race ')

    expect(vi.mocked(fetchUserActivitiesPage).mock.lastCall?.[0]).toEqual({
      userId: userUuid(7),
      page: 1,
      numRecords: 25,
      filters: {
        types: ['multisport'],
        startDate: '2026-01-01',
        endDate: '2026-06-30',
        nameSearch: 'race',
      },
      sortBy: 'distance',
      sortOrder: 'asc',
    })
    expect(search.activityTotal.value).toBe(60)
    expect(search.activityTotalPages.value).toBe(3)
  })

  it('returns to the first page when a filter changes', async () => {
    const search = mountSearch()
    await typeTerm(search, 'race')
    search.activityPage.value = 3
    await flushPromises()

    search.activityCategory.value = 'cycling'
    await flushPromises()

    expect(search.activityPage.value).toBe(1)
  })

  it('sends one request, for the first page, when a filter changes past the first page', async () => {
    const search = mountSearch()
    await typeTerm(search, 'race')
    search.activityPage.value = 3
    await flushPromises()
    vi.mocked(fetchUserActivitiesPage).mockClear()

    search.activityCategory.value = 'cycling'
    await flushPromises()

    expect(vi.mocked(fetchUserActivitiesPage).mock.calls.map(([request]) => request.page)).toEqual([
      1,
    ])
  })
})
