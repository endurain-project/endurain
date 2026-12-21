import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { storeToRefs } from 'pinia'
import { useQueries, useQuery } from '@tanstack/vue-query'

import type {
  EffectiveThresholds,
  Threshold,
  ThresholdEdit,
  ThresholdInput,
  TrainingSport,
} from '@/features/training/types'

import { useInvalidatingMutation } from '@/composables/useInvalidatingMutation'
import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  createThreshold,
  deleteThreshold,
  fetchEffectiveThresholds,
  fetchThresholds,
  updateThreshold,
} from '@/features/training/services/thresholds'
import { trainingSportOf } from '@/features/training/utils/trainingSport'

/**
 * Reads the effective values of the sport a query's key names. The sport comes from the key: a retry must not fetch
 * a sport another caller has moved to.
 *
 * @param context - The query context: its key and abort signal.
 * @returns The effective values.
 */
function fetchEffectiveOfKey({
  queryKey,
  signal,
}: {
  queryKey: readonly unknown[]
  signal: AbortSignal
}): Promise<EffectiveThresholds> {
  return fetchEffectiveThresholds(signal, trainingSportOf(queryKey[2]))
}

/**
 * The authenticated user's recorded threshold values. Gated on authentication so it never fires on
 * the login screen.
 *
 * @returns The TanStack Query result for the threshold list.
 */
export function useThresholdsQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.training.thresholds(),
    queryFn: ({ signal }) => fetchThresholds(signal),
    enabled: isAuthenticated,
  })
}

/**
 * The threshold values in force today, with their source. Gated on authentication.
 *
 * @param sport - The sport the values are for, reactive; all sports when absent or `null`.
 * @param enabled - Whether the values are needed, reactive; they are by default.
 * @returns The TanStack Query result for the effective values.
 */
export function useEffectiveThresholdsQuery(
  sport?: MaybeRefOrGetter<TrainingSport | null>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: computed(() => queryKeys.training.effective(toValue(sport))),
    queryFn: fetchEffectiveOfKey,
    enabled: computed(() => isAuthenticated.value && toValue(enabled)),
  })
}

/**
 * The threshold values in force today for each of several sports, through the same query (and key) as
 * {@link useEffectiveThresholdsQuery}, so either finds them cached. Gated on authentication.
 *
 * @param sports - The sports to read, reactive.
 * @returns A reactive list of each sport's values, index-aligned with `sports`; each `null` until loaded.
 */
export function useEffectiveThresholdsBySportQueries(sports: MaybeRefOrGetter<TrainingSport[]>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQueries({
    queries: computed(() =>
      toValue(sports).map((sport) => ({
        queryKey: queryKeys.training.effective(sport),
        queryFn: fetchEffectiveOfKey,
        enabled: isAuthenticated.value,
      })),
    ),
    combine: (results): (EffectiveThresholds | null)[] =>
      results.map((result) => result.data ?? null),
  })
}

/**
 * Create mutation. Invalidates every training query on settle so the history and the effective
 * values refetch, and the activities, whose heart-rate zones derive from the thresholds.
 *
 * @returns The TanStack Query mutation for recording a threshold.
 */
export function useCreateThresholdMutation() {
  return useInvalidatingMutation<Threshold, ThresholdInput>({
    mutationKey: queryKeys.training.all(),
    alsoInvalidate: [queryKeys.activities.all()],
    mutationFn: (input) => createThreshold(input),
  })
}

/**
 * Update mutation. Invalidates every training query on settle, and the activities, whose
 * heart-rate zones derive from the thresholds.
 *
 * @returns The TanStack Query mutation for changing a threshold.
 */
export function useUpdateThresholdMutation() {
  return useInvalidatingMutation<Threshold, { id: string; edit: ThresholdEdit; version: number }>({
    mutationKey: queryKeys.training.all(),
    alsoInvalidate: [queryKeys.activities.all()],
    mutationFn: ({ id, edit, version }) => updateThreshold(id, edit, version),
  })
}

/**
 * Delete mutation. Invalidates every training query on settle, and the activities, whose
 * heart-rate zones derive from the thresholds.
 *
 * @returns The TanStack Query mutation for deleting a threshold.
 */
export function useDeleteThresholdMutation() {
  return useInvalidatingMutation<void, { id: string; version: number }>({
    mutationKey: queryKeys.training.all(),
    alsoInvalidate: [queryKeys.activities.all()],
    mutationFn: ({ id, version }) => deleteThreshold(id, version),
  })
}
