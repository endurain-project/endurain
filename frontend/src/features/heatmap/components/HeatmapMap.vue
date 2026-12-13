<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HeatmapInstance, HeatPoint, MapViewport } from '@/composables/useMapProvider'

import { EmptyState } from '@/components/ui/empty-state'
import { useMapProvider } from '@/composables/useMapProvider'
import { useRenderProvidersReady } from '@/providers'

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
const ready = useRenderProvidersReady()
const container = ref<HTMLElement | null>(null)
const isAvailable = ref(useMapProvider().isAvailable)
let instance: HeatmapInstance | null = null

/** Mounts the heatmap once the provider is ready and the container exists. */
function mountMap(): void {
  if (instance || !container.value || !ready.value) {
    return
  }
  const { provider, isAvailable: available } = useMapProvider()
  isAvailable.value = available
  if (!available) {
    return
  }
  instance = provider.mountHeatmap(container.value, {
    onViewportChange: (viewport) => emit('viewport-change', viewport),
  })
  instance.setPoints(props.points, props.cellSizePx)
}

/**
 * Fits the map to a box.
 *
 * @param bounds - `[[south, west], [north, east]]`.
 */
function fitBounds(bounds: [[number, number], [number, number]]): void {
  instance?.fitBounds(bounds)
}

defineExpose({ fitBounds })

onMounted(mountMap)
watch(ready, mountMap)
watch(
  () => props.points,
  (points) => instance?.setPoints(points, props.cellSizePx),
)

onBeforeUnmount(() => {
  instance?.destroy()
  instance = null
})
</script>

<template>
  <!-- `isolate` keeps Leaflet's panes and controls (z-index up to 1000) under the sticky navbar. -->
  <div class="relative isolate size-full overflow-hidden bg-muted">
    <div
      v-if="isAvailable || !ready"
      ref="container"
      class="size-full"
      role="img"
      :aria-label="t('activities.heatmap.mapLabel')"
    />
    <EmptyState
      v-else
      class="size-full justify-center"
      :title="t('activities.heatmap.unavailable.title')"
      :description="t('activities.heatmap.unavailable.description')"
    />
  </div>
</template>
