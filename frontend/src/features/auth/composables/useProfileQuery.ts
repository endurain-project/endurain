import { storeToRefs } from 'pinia'
import { useQuery, type QueryClient } from '@tanstack/vue-query'

import type { ProfileDetails } from '@/features/auth/types'

import { fetchProfile } from '@/features/auth/services/profile'
import { useAuthStore } from '@/features/auth/stores/auth'
import { queryKeys } from '@/services/queryKeys'

/**
 * The authenticated user's full settings profile. Gated on authentication.
 *
 * @returns The TanStack Query result for the profile.
 */
export function useProfileQuery() {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useQuery({
    queryKey: queryKeys.profile.detail(),
    queryFn: ({ signal }) => fetchProfile(signal),
    enabled: isAuthenticated,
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
