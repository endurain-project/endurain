<script setup lang="ts">
import { ref, watch } from 'vue'

import type {
  MapOverviewLine,
  MapPin,
  MapRenderOptions,
  MapTrack,
} from '@/composables/useMapProvider'

import MapUnavailable from '@/components/MapUnavailable.vue'
import { useMountedMap } from '@/composables/useMountedMap'
import MapRecenterButton from '@/features/activities/components/MapRecenterButton.vue'

const props = withDefaults(
  defineProps<{
    /** The lines of the activity and its start/finish markers. */
    track: MapTrack
    /** Whether the map responds to pan/zoom. */
    interactive?: boolean
    /** Places marked on the map, the most important first. */
    pins?: readonly MapPin[]
    /** Part of the track to stress; none for `null`. */
    highlight?: MapOverviewLine | null
  }>(),
  { interactive: true, pins: () => [], highlight: null },
)

const emit = defineEmits<{
  /** The pointer entered a pin, or left it for `null`. */
  pinHover: [id: string | null]
  /** A pin was clicked or tapped. */
  pinSelect: [id: string]
}>()

const container = ref<HTMLElement | null>(null)

/** What the map draws now. */
function renderOptions(): MapRenderOptions {
  return {
    track: props.track,
    interactive: props.interactive,
    pins: props.pins,
    highlight: props.highlight,
    onPinHover: (id) => emit('pinHover', id),
    onPinSelect: (id) => emit('pinSelect', id),
  }
}

const { instance, mountMap, unavailable } = useMountedMap(container, (target, provider) =>
  provider.mount(target, renderOptions()),
)

/** Re-fits the map to the lines that are not muted after the user has panned or zoomed. */
function recenter(): void {
  instance()?.recenter()
}

watch(
  () => [props.track, props.pins, props.highlight],
  () => {
    const map = instance()
    if (!map) {
      mountMap()
      return
    }
    map.update(renderOptions())
  },
)
</script>

<template>
  <!-- Fills its parent, which controls the height (e.g. a gallery slide).
       `isolate` creates stacking contexts so MapLibre's controls and
       markers stay contained and never paint over the
       sticky navbar (z-40), the bottom nav or the recenter control. -->
  <div class="relative isolate size-full overflow-hidden bg-muted">
    <MapUnavailable v-if="unavailable" />
    <div
      v-else
      ref="container"
      class="isolate size-full"
      role="img"
      :aria-label="$t('activities.map.label')"
    />
    <MapRecenterButton
      v-if="interactive && !unavailable"
      :label="$t('activities.map.recenter')"
      @click="recenter"
    />
  </div>
</template>
