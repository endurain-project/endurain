import { readonly, ref } from 'vue'
import { useQuery } from '@tanstack/vue-query'

import { fetchUpgradeStatus } from '@/features/upgrade/services/upgrade'
import { queryKeys } from '@/services/queryKeys'

/** How often the upgrade screen asks how far the upgrade is. */
export const UPGRADE_POLL_MS = 10_000

/**
 * Set once a request was refused because the server is upgrading its stored data. Like the configuration error it
 * is set during bootstrap, before Pinia exists, and the page reloads once the upgrade is done.
 */
const upgradeInProgress = ref(false)

/** Records that the server refused a request because it is upgrading its stored data. */
export function markUpgradeInProgress(): void {
  upgradeInProgress.value = true
}

/**
 * Exposes whether the server is upgrading its stored data, so the shell shows the upgrade screen instead of the app.
 *
 * @returns The read-only {@link upgradeInProgress} flag.
 */
export function useUpgradeInProgress() {
  return { upgradeInProgress: readonly(upgradeInProgress) }
}

/**
 * Polls how far the server's upgrade of its stored data is, until it reports it done.
 *
 * @returns The TanStack Query result for the upgrade status.
 */
export function useUpgradeStatusQuery() {
  return useQuery({
    queryKey: queryKeys.public.upgrade(),
    queryFn: fetchUpgradeStatus,
    refetchInterval: (state) => (state.state.data?.in_progress === false ? false : UPGRADE_POLL_MS),
  })
}
