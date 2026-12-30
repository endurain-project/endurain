<script setup lang="ts">
import { DAY_METRICS, type DayMetricId } from '@/features/calendar/dayMetrics'
import { useDayMetricFormat } from '@/features/calendar/composables/useDayMetricFormat'
import { cn } from '@/lib/utils'

/** A row of toggles, one for each metric a day can show. */
defineProps<{
  /** What the row chooses. */
  label: string
  /** The metrics that are on. */
  active: readonly DayMetricId[]
  /** Whether a day has no room for another metric, so only those that are on can be changed. */
  full: boolean
}>()

const emit = defineEmits<{
  toggle: [id: DayMetricId]
}>()

const { metricLabel } = useDayMetricFormat()
</script>

<template>
  <div role="group" :aria-label="label" class="flex gap-2">
    <button
      v-for="metric in DAY_METRICS"
      :key="metric.id"
      type="button"
      :aria-pressed="active.includes(metric.id)"
      :disabled="full && !active.includes(metric.id)"
      :class="
        cn(
          'inline-flex min-h-11 shrink-0 cursor-pointer items-center gap-1.5 rounded-badge border px-3 text-meta font-medium whitespace-nowrap outline-none transition-colors focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 lg:min-h-8',
          active.includes(metric.id)
            ? 'border-primary bg-accent text-accent-foreground'
            : 'border-border bg-card text-muted-foreground enabled:hover:text-foreground',
        )
      "
      @click="emit('toggle', metric.id)"
    >
      <component :is="metric.icon" class="size-3.5 shrink-0" aria-hidden="true" />
      {{ metricLabel(metric) }}
    </button>
  </div>
</template>
