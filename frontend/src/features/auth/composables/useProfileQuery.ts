import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { storeToRefs } from 'pinia'
import { useQuery, type QueryClient } from '@tanstack/vue-query'

import type { ProfileDetails } from '@/features/auth/types'

import { fetchProfile } from '@/features/auth/services/profile'
import { useAuthStore } from '@/features/auth/stores/auth'
import { queryKeys } from '@/services/queryKeys'

/**
 * The authenticated user's full settings profile. Gated on authentication.
 *
 * @param enabled - Reactive; whether the caller needs the profile now.
 * @returns The TanStack Query result for the profile.
 */
export function useProfileQuery(enabled: MaybeRefOrGetter<boolean> = true) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.profile.detail(),
    queryFn: ({ signal }) => fetchProfile(signal),
    enabled: computed(() => isAuthenticated.value && toValue(enabled)),
  })
}

/**
 * Invalidates health data when the height changed, since BMI derives from it.
 *
 * @param client - The active query client.
 * @param previous - The profile as cached before the save, which a read during it may replace.
 * @param height - Successfully persisted height in centimetres, or `null`.
 */
export function invalidateHeightDependentQueries(
  client: QueryClient,
  previous: ProfileDetails | undefined,
  height: ProfileDetails['height'] | undefined,
): void {
  if (height === undefined) {
    return
  }
  if (previous?.height === height) {
    return
  }
  void client.invalidateQueries({ queryKey: queryKeys.health.all() })
}
