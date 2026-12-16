<script setup lang="ts">
import { ref, watch } from 'vue'

import type { MapTrack } from '@/composables/useMapProvider'

import MapRecenterButton from '@/features/activities/components/MapRecenterButton.vue'
import { useMountedMap } from '@/features/activities/composables/useMountedMap'

const props = withDefaults(
  defineProps<{
    /** The lines of the activity and its start/finish markers. */
    track: MapTrack
    /** Whether the map responds to pan/zoom. */
    interactive?: boolean
  }>(),
  { interactive: true },
)

const container = ref<HTMLElement | null>(null)

const { instance, mountMap } = useMountedMap(container, (target, provider) =>
  provider.mount(target, { track: props.track, interactive: props.interactive }),
)

/** Re-fits the map to the lines that are not muted after the user has panned or zoomed. */
function recenter(): void {
  instance()?.recenter()
}

watch(
  () => props.track,
  (track) => {
    const map = instance()
    if (!map) {
      mountMap()
      return
    }
    map.update({ track, interactive: props.interactive })
  },
)
</script>

<template>
  <!-- Fills its parent, which controls the height (e.g. a gallery slide).
       `isolate` creates stacking contexts so Leaflet's internal panes and
       controls (z-index up to 1000) stay contained and never paint over the
       sticky navbar (z-40), the bottom nav or the recenter control. -->
  <div class="relative isolate size-full overflow-hidden bg-muted">
    <div
      ref="container"
      class="isolate size-full"
      role="img"
      :aria-label="$t('activities.map.label')"
    />
    <MapRecenterButton
      v-if="interactive"
      :label="$t('activities.map.recenter')"
      @click="recenter"
    />
  </div>
</template>
