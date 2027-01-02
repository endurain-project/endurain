<script setup lang="ts">
import { ref, watch } from 'vue'

import type {
  GeoPoint,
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
    /**
     * The stretch of the activity's route a draft trim would keep: drawn at full strength while the rest fades.
     */
    preview?: GeoPoint[] | null
  }>(),
  { interactive: true, pins: () => [], highlight: null, preview: null },
)

const emit = defineEmits<{
  /** The pointer entered a pin, or left it for `null`. */
  pinHover: [id: string | null]
  /** A pin was clicked or tapped. */
  pinSelect: [id: string]
}>()

const container = ref<HTMLElement | null>(null)

const { instance, mountMap, unavailable } = useMountedMap(container, (target, provider) =>
  provider.mount(target, options()),
)

/** The track for the current props, with emphasis at the ends of a drafted stretch. */
function options(): MapRenderOptions {
  const preview = props.preview && props.preview.length > 0 ? props.preview : null
  const first = preview?.[0] ?? props.track.start
  const last = preview?.[preview.length - 1] ?? props.track.finish
  return {
    track: {
      ...props.track,
      start: first,
      finish: last,
      ...(preview === null ? {} : { preview }),
    },
    interactive: props.interactive,
    pins: props.pins,
    highlight: props.highlight,
    onPinHover: (id) => emit('pinHover', id),
    onPinSelect: (id) => emit('pinSelect', id),
    // Every drag tick re-renders the preview, and each one has to hold the view the drag started with.
    fitOnUpdate: preview === null,
  }
}

/** Re-fits the map to the lines that are not muted after the user has panned or zoomed. */
function recenter(): void {
  instance()?.recenter()
}

watch(options, (next) => {
  const map = instance()
  if (!map) {
    mountMap()
    return
  }
  map.update(next)
})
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
