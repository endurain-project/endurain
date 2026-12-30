<script setup lang="ts">
import { computed } from 'vue'

import type { RecordEffort } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatEffort } from '@/features/activities/utils/records'
import { cn } from '@/lib/utils'

const props = defineProps<{
  effort: RecordEffort
  units: Units
  /** Shows the value as the main number of its block. */
  prominent?: boolean
}>()

const { formatMetric } = useUnitFormat()

const shown = computed(() => formatEffort(props.effort, props.units))
</script>

<template>
  <!-- The pace or speed moves to its own line rather than breaking inside a value. -->
  <span class="inline-flex flex-wrap items-baseline gap-x-2">
    <span
      :class="
        cn(
          'whitespace-nowrap font-medium text-foreground',
          prominent && 'text-metric leading-tight',
        )
      "
    >
      {{ shown.value ? formatMetric(shown.value) : '--' }}
    </span>
    <template v-if="shown.tempo">
      {{ ' ' }}
      <span class="whitespace-nowrap text-muted-foreground">{{ formatMetric(shown.tempo) }}</span>
    </template>
  </span>
</template>
