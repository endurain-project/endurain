import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { storeToRefs } from 'pinia'
import { useQuery, useQueryClient } from '@tanstack/vue-query'

import type { TrainingLoadRange, TrainingLoadSettings } from '@/features/training/types'
import type { PeriodRange } from '@/utils/datetime'

import { useInvalidatingMutation } from '@/composables/useInvalidatingMutation'
import { LOAD_UPDATING_POLL_MS } from '@/features/training/constants'
import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  fetchActivityTrainingLoad,
  fetchActivityTrainingLoads,
  fetchTrainingLoad,
  fetchTrainingLoadSettings,
  updateTrainingLoadSettings,
} from '@/features/training/services/load'

/**
 * The daily fitness, fatigue and form of a date window. Gated on authentication so it never fires on
 * the login screen. Read again every {@link LOAD_UPDATING_POLL_MS} while the backend says the days are
 * being recomputed after a change.
 *
 * @param range - The reactive window.
 * @returns The TanStack Query result for the series.
 */
export function useTrainingLoadQuery(range: MaybeRefOrGetter<TrainingLoadRange>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: computed(() => {
      const { startDate, endDate } = toValue(range)
      return queryKeys.training.loadSeries(startDate, endDate)
    }),
    queryFn: ({ signal }) => fetchTrainingLoad(toValue(range), signal),
    enabled: isAuthenticated,
    refetchInterval: (query) => (query.state.data?.updating ? LOAD_UPDATING_POLL_MS : false),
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

/**
 * The training loads of the authenticated user's activities between two dates, for a view that shows them all at
 * once. Gated on authentication.
 *
 * @param range - Reactive first and last day.
 * @returns The TanStack Query result for the activity loads.
 */
export function useActivityTrainingLoadsQuery(range: MaybeRefOrGetter<PeriodRange>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: computed(() => {
      const { startDate, endDate } = toValue(range)
      return queryKeys.training.activityLoads(startDate, endDate)
    }),
    queryFn: ({ signal }) => fetchActivityTrainingLoads(toValue(range), signal),
    enabled: isAuthenticated,
  })
}

/**
 * How the authenticated user's training load is measured. Gated on authentication.
 *
 * @returns The TanStack Query result for the settings.
 */
export function useTrainingLoadSettingsQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.training.loadSettings(),
    queryFn: ({ signal }) => fetchTrainingLoadSettings(signal),
    enabled: isAuthenticated,
  })
}

/**
 * Settings mutation. Caches the stored settings, so the next write carries their new version even when
 * the refetch fails, and invalidates every training load query on settle, as each load depends on them.
 *
 * @returns The TanStack Query mutation for replacing the settings.
 */
export function useUpdateTrainingLoadSettingsMutation() {
  const client = useQueryClient()

  return useInvalidatingMutation<TrainingLoadSettings, TrainingLoadSettings>({
    mutationKey: queryKeys.training.loads(),
    mutationFn: async (settings) => {
      const stored = await updateTrainingLoadSettings(settings)
      client.setQueryData(queryKeys.training.loadSettings(), stored)
      return stored
    },
  })
}
