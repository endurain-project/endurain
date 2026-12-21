import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { storeToRefs } from 'pinia'
import { useQuery } from '@tanstack/vue-query'

import type {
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
    // The sport comes from the key: a retry must not fetch a sport another caller has moved to.
    queryFn: ({ queryKey, signal }) =>
      fetchEffectiveThresholds(signal, trainingSportOf(queryKey[2])),
    enabled: computed(() => isAuthenticated.value && toValue(enabled)),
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
