import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { useInfiniteQuery, useQuery } from '@tanstack/vue-query'

import type { BestEffortHistorySlice, RecordSport, RecordType } from '@/features/activities/types'

import { useAuthStore } from '@/features/auth/stores/auth'
import {
  fetchActivityBestEfforts,
  fetchBestEffortHistory,
  fetchUserRecords,
} from '@/features/activities/services/bestEfforts'
import { queryKeys } from '@/services/queryKeys'

/**
 * Loads an activity's best efforts, which only a signed-in viewer is served. The activity detail seeds them, so this
 * makes a request only when they did not arrive in full or have gone stale.
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate (typically "activity loaded").
 * @returns The TanStack query result for the best efforts.
 */
export function useActivityBestEffortsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.activityBestEfforts(toValue(id) ?? '')),
    queryFn: ({ signal }) => fetchActivityBestEfforts(toValue(id) ?? '', signal),
    enabled: computed(() => auth.isAuthenticated && !!toValue(id) && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * Loads a user's records for one sport.
 *
 * @param userId - Reactive id of the user whose records they are.
 * @param sport - Reactive sport.
 * @returns The TanStack query result for the records.
 */
export function useUserRecordsQuery(
  userId: MaybeRefOrGetter<string>,
  sport: MaybeRefOrGetter<RecordSport>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.userRecords(toValue(userId), toValue(sport))),
    queryFn: ({ signal }) => fetchUserRecords(toValue(userId), toValue(sport), signal),
    enabled: computed(() => auth.isAuthenticated),
  })
}

/**
 * Loads a user's efforts for one record, newest activity first, a slice at a time.
 *
 * @param userId - Reactive id of the user whose efforts they are.
 * @param recordType - Reactive record.
 * @returns The TanStack infinite-query result; each page is a {@link BestEffortHistorySlice}.
 */
export function useBestEffortHistoryQuery(
  userId: MaybeRefOrGetter<string>,
  recordType: MaybeRefOrGetter<RecordType>,
) {
  const auth = useAuthStore()

  return useInfiniteQuery({
    queryKey: computed(() =>
      queryKeys.activities.bestEffortHistory(toValue(userId), toValue(recordType)),
    ),
    queryFn: ({ pageParam, signal }) =>
      fetchBestEffortHistory(toValue(userId), toValue(recordType), pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (lastSlice: BestEffortHistorySlice) => lastSlice.nextCursor ?? undefined,
    enabled: computed(() => auth.isAuthenticated),
  })
}
