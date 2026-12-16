import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { storeToRefs } from 'pinia'
import { useQuery } from '@tanstack/vue-query'

import type { TrainingLoadRange } from '@/features/training/types'

import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import { fetchActivityTrainingLoad, fetchTrainingLoad } from '@/features/training/services/load'

/**
 * The daily fitness, fatigue and form of a date window. Gated on authentication so it never fires on
 * the login screen.
 *
 * @param range - The reactive window, by its first day.
 * @returns The TanStack Query result for the series.
 */
export function useTrainingLoadQuery(range: MaybeRefOrGetter<TrainingLoadRange>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: computed(() => queryKeys.training.loadSeries(toValue(range).startDate)),
    queryFn: ({ signal }) => fetchTrainingLoad(toValue(range), signal),
    enabled: isAuthenticated,
  })
}

/**
 * The training load of one activity. Runs only when authenticated, the id is known and `enabled` is
 * true (the owner; the route answers 404 to anyone else).
 *
 * @param id - The reactive activity id, or `null` when unknown.
 * @param enabled - Whether the caller may read the load.
 * @returns The TanStack Query result for the activity load.
 */
export function useActivityTrainingLoadQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: computed(() => queryKeys.training.activityLoad(toValue(id) ?? '')),
    queryFn: ({ signal }) => fetchActivityTrainingLoad(toValue(id) ?? '', signal),
    enabled: computed(() => isAuthenticated.value && toValue(id) !== null && toValue(enabled)),
  })
}
