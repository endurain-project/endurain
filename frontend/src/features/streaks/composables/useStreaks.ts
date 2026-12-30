import { storeToRefs } from 'pinia'
import { useQuery, useQueryClient } from '@tanstack/vue-query'

import type { StreakSettings } from '@/features/streaks/types'

import { useInvalidatingMutation } from '@/composables/useInvalidatingMutation'
import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  fetchMyWeeklyStreak,
  fetchStreakSettings,
  updateStreakSettings,
} from '@/features/streaks/services/streaks'

/**
 * The authenticated user's weekly streak. Gated on authentication.
 *
 * @returns The TanStack Query result for the streak.
 */
export function useMyWeeklyStreakQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.activities.streak(),
    queryFn: ({ signal }) => fetchMyWeeklyStreak(signal),
    enabled: isAuthenticated,
  })
}

/**
 * What a week needs to keep the authenticated user's streak. Gated on authentication.
 *
 * @returns The TanStack Query result for the settings.
 */
export function useStreakSettingsQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.profile.streakSettings(),
    queryFn: ({ signal }) => fetchStreakSettings(signal),
    enabled: isAuthenticated,
  })
}

/**
 * Settings mutation. Caches the stored settings, so the next write carries their new version even when
 * the refetch fails, and invalidates every streak on settle, as each depends on them.
 *
 * @returns The TanStack Query mutation for replacing the settings.
 */
export function useUpdateStreakSettingsMutation() {
  const client = useQueryClient()

  return useInvalidatingMutation<StreakSettings, StreakSettings>({
    mutationKey: queryKeys.profile.streakSettings(),
    mutationFn: async (settings) => {
      const stored = await updateStreakSettings(settings)
      client.setQueryData(queryKeys.profile.streakSettings(), stored)
      return stored
    },
    alsoInvalidate: [queryKeys.activities.streak(), queryKeys.activities.profileOverviews()],
  })
}
