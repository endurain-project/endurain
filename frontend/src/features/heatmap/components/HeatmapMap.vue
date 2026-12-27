<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HeatPoint, MapViewport } from '@/composables/useMapProvider'

import MapUnavailable from '@/components/MapUnavailable.vue'
import { useMountedMap } from '@/composables/useMountedMap'

const props = defineProps<{
  /** Weighted cells to draw. */
  points: HeatPoint[]
  /** Side of a cell in screen pixels, at the zoom the cells were built for. */
  cellSizePx: number
}>()

const emit = defineEmits<{
  /** The visible viewport, once after mounting and after every pan or zoom. */
  'viewport-change': [viewport: MapViewport]
}>()

const { t } = useI18n()
const container = ref<HTMLElement | null>(null)

const { instance, unavailable } = useMountedMap(container, (target, provider) => {
  const heatmap = provider.mountHeatmap(target, {
    onViewportChange: (viewport) => emit('viewport-change', viewport),
  })
  heatmap.setPoints(props.points, props.cellSizePx)
  return heatmap
})

/**
 * Fits the map to a box.
 *
 * @param bounds - `[[south, west], [north, east]]`.
 */
function fitBounds(bounds: [[number, number], [number, number]]): void {
  instance()?.fitBounds(bounds)
}

defineExpose({ fitBounds })

watch(
  () => props.points,
  (points) => instance()?.setPoints(points, props.cellSizePx),
)
</script>

<template>
  <!-- `isolate` keeps MapLibre's controls under the sticky navbar. -->
  <div class="relative isolate size-full overflow-hidden bg-muted">
    <MapUnavailable v-if="unavailable" />
    <div
      v-else
      ref="container"
      class="size-full"
      role="img"
      :aria-label="t('activities.heatmap.mapLabel')"
    />
  </div>
</template>
