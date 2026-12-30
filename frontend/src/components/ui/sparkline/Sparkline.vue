<script setup lang="ts">
import { computed } from 'vue'

/**
 * A small trend line without axes, for a value's recent history beside the value itself. A `null`
 * leaves a gap, and a value with no neighbour shows as a dot. Decorative: the value it sits beside
 * carries the meaning, so it is hidden from assistive technology.
 */
const props = defineProps<{
  /** The values, oldest first, evenly spaced; `null` where there is none. */
  values: readonly (number | null)[]
}>()

/** The drawing's coordinate space; the line keeps its width however the SVG is stretched. */
const WIDTH = 100
const HEIGHT = 24
const INSET = 3

/** The SVG path: one segment per run of values, each starting where a gap ends. */
const path = computed(() => {
  const known = props.values.filter((value): value is number => value !== null)
  if (known.length === 0) {
    return ''
  }
  const min = Math.min(...known)
  const span = Math.max(...known) - min
  const step = props.values.length > 1 ? WIDTH / (props.values.length - 1) : 0
  let drawn = ''
  let previous: number | null = null
  props.values.forEach((value, index) => {
    if (value !== null) {
      const x = props.values.length > 1 ? index * step : WIDTH / 2
      // A flat series sits in the middle; otherwise the lowest value is at the bottom.
      const y =
        span === 0 ? HEIGHT / 2 : HEIGHT - INSET - ((value - min) / span) * (HEIGHT - 2 * INSET)
      drawn += previous === null ? `M${x} ${y}l0 0` : `L${x} ${y}`
    }
    previous = value
  })
  return drawn
})
</script>

<template>
  <svg
    v-if="path"
    :viewBox="`0 0 ${WIDTH} ${HEIGHT}`"
    preserveAspectRatio="none"
    class="h-6 w-full overflow-visible text-brand"
    aria-hidden="true"
    data-testid="sparkline"
  >
    <path
      :d="path"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      vector-effect="non-scaling-stroke"
    />
  </svg>
</template>
