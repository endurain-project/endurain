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

import { queryKeys } from '@/services/queryKeys'
import { useDebouncedRef } from '@/composables/useDebouncedRef'
import { useAuthStore } from '@/features/auth/stores/auth'
import { fetchHeatmap } from '@/features/heatmap/services/heatmap'
import { covers, toFetchArea } from '@/features/heatmap/utils/area'

/** How long the map must stay still before its viewport is read, in milliseconds. */
const VIEWPORT_DEBOUNCE_MS = 300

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
