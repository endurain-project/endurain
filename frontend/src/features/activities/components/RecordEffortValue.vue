<script setup lang="ts">
import { computed } from 'vue'

import type { BestEffort } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatEffort } from '@/features/activities/utils/records'

const props = defineProps<{
  effort: BestEffort
  units: Units
}>()

const { formatMetric } = useUnitFormat()

const shown = computed(() => formatEffort(props.effort, props.units))
</script>

<template>
  <!-- The pace or speed moves to its own line rather than breaking inside a value. -->
  <span class="inline-flex flex-wrap gap-x-2">
    <span class="whitespace-nowrap font-medium text-foreground">
      {{ shown.value ? formatMetric(shown.value) : '--' }}
    </span>
    <template v-if="shown.tempo">
      {{ ' ' }}
      <span class="whitespace-nowrap text-muted-foreground">{{ formatMetric(shown.tempo) }}</span>
    </template>
  </span>
</template>
