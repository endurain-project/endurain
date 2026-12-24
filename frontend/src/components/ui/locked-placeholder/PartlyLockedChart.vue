<script setup lang="ts">
import LockedPlaceholder from './LockedPlaceholder.vue'

/**
 * Lays out a chart whose first days the server does not send: a placeholder stands in for them, before the chart
 * in the slot. Without such days it is the chart alone.
 */
withDefaults(
  defineProps<{
    /** What the chart draws: lines or bars. */
    shape: 'curve' | 'bars'
    /** The share of the charted time that is left out, from 0 to 1. */
    lockedShare?: number
  }>(),
  { lockedShare: 0 },
)
</script>

<template>
  <div class="flex">
    <!-- Capped, so that over a long window the days the chart draws stay readable. -->
    <LockedPlaceholder
      v-if="lockedShare > 0"
      :shape="shape"
      class="h-56 max-w-1/2 shrink-0 sm:max-w-2/3"
      :style="{ width: `${100 * lockedShare}%` }"
    />
    <slot />
  </div>
</template>
