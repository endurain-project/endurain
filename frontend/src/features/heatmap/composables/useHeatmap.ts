/**
 * TanStack Query composable for the route heatmap. The map reports its viewport
 * after every pan or zoom; the viewport is debounced, and a new area is fetched
 * only when it leaves the area already fetched or changes zoom, which keeps
 * panning well inside the backend's rate limit. The last cells received stay on
 * screen while the next load and when a request fails.
 */

import { computed, ref, toValue, watch, type MaybeRefOrGetter } from 'vue'
import { storeToRefs } from 'pinia'
import { keepPreviousData, useQuery } from '@tanstack/vue-query'

import type { MapViewport } from '@/composables/useMapProvider'
import type { HeatmapArea, HeatmapData, HeatmapFilters } from '@/features/heatmap/types'

import { shouldRetryQuery } from '@/plugins/vueQuery'
import { isProblem } from '@/services/problems'
import { queryKeys } from '@/services/queryKeys'
import { useDebouncedRef } from '@/composables/useDebouncedRef'
import { useAuthStore } from '@/features/auth/stores/auth'
import { fetchHeatmap } from '@/features/heatmap/services/heatmap'
import { covers, toFetchArea } from '@/features/heatmap/utils/area'

/** How long the map must stay still before its viewport is read, in milliseconds. */
const VIEWPORT_DEBOUNCE_MS = 300
/** How many times a rate-limited read waits and tries again before it is an error. */
const MAX_RATE_LIMIT_RETRIES = 2
/** How long any other failed read waits before it is tried again, in milliseconds. */
const RETRY_DELAY_MS = 1000

/**
 * How long the server asked to wait before another read.
 *
 * @param error - The error the read failed with.
 * @returns The wait in milliseconds, or null when the read was not rate limited or no wait was given.
 */
function rateLimitWaitMs(error: unknown): number | null {
  return isProblem(error, 'too-many-requests') && error.retryAfterSeconds !== null
    ? error.retryAfterSeconds * 1000
    : null
}

/**
 * The caller's route heatmap for the map's current viewport.
 *
 * @param viewport - Reactive visible viewport, null until the map reports one.
 * @param filters - Reactive type and date filters.
 * @returns The TanStack query result, and `heatmap`, the last answer received.
 */
export function useHeatmapQuery(
  viewport: MaybeRefOrGetter<MapViewport | null>,
  filters: MaybeRefOrGetter<HeatmapFilters>,
) {
  const { isAuthenticated } = storeToRefs(useAuthStore())
  const settledViewport = useDebouncedRef(() => toValue(viewport), null, VIEWPORT_DEBOUNCE_MS)
  const area = ref<HeatmapArea | null>(null)

  watch(settledViewport, (next) => {
    if (next && !(area.value && covers(area.value, next))) {
      area.value = toFetchArea(next)
    }
  })

  const query = useQuery({
    queryKey: computed(() => queryKeys.activities.heatmap({ ...area.value, ...toValue(filters) })),
    // `enabled` holds the query until an area is known.
    queryFn: ({ signal }) => fetchHeatmap(area.value as HeatmapArea, toValue(filters), signal),
    placeholderData: keepPreviousData,
    // Exploring the map fast can spend the rate limit: wait as long as the server asks, then read again.
    retry: (failureCount, error) =>
      rateLimitWaitMs(error) === null
        ? shouldRetryQuery(failureCount, error)
        : failureCount < MAX_RATE_LIMIT_RETRIES,
    retryDelay: (_failureCount, error) => rateLimitWaitMs(error) ?? RETRY_DELAY_MS,
    enabled: computed(() => isAuthenticated.value && area.value !== null),
  })

  // TanStack drops `data` when a request fails; the map keeps what it last drew.
  const heatmap = ref<HeatmapData | null>(null)
  watch(query.data, (data) => {
    if (data) {
      heatmap.value = data
    }
  })

  return { ...query, heatmap }
}
