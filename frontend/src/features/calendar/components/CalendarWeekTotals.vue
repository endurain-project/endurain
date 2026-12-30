<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Lock } from '@lucide/vue'

import type { ActivitySummary } from '@/features/activities/types'
import type { DayMetricValues } from '@/features/calendar/composables/useDayMetricValues'

import { Skeleton } from '@/components/ui/skeleton'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { useDayMetricFormat } from '@/features/calendar/composables/useDayMetricFormat'
import { weekValue } from '@/features/calendar/utils/calendarDays'
import { formatHoursMinutes } from '@/features/health/utils/healthFormat'
import { formatNumber } from '@/utils/formatNumber'

/**
 * The totals of one week: the time and number of its activities, and each metric over its days. The activities hidden
 * from everyone are left out, as in the summary.
 */
const props = defineProps<{
  /** The seven days of the week as `YYYY-MM-DD`. */
  week: readonly string[]
  /** The activities of each day that has any. */
  days: ReadonlyMap<string, readonly ActivitySummary[]>
  metrics: readonly DayMetricValues[]
}>()

const { t } = useI18n()
const { duration } = useUnitFormat()
const { metricLabel, metricText } = useDayMetricFormat()

const counted = computed(() =>
  props.week.flatMap((day) => props.days.get(day) ?? []).filter((activity) => !activity.isHidden),
)
const time = computed(() =>
  formatHoursMinutes(
    counted.value.reduce((total, activity) => total + (activity.totalTimerTime ?? 0), 0),
    duration,
  ),
)

const rows = computed(() =>
  props.metrics.map(({ metric, values, locked, isPending }) => {
    const value = weekValue(values, props.week, metric.week)
    const name = metricLabel(metric)
    return {
      id: metric.id,
      icon: metric.icon,
      label: metric.week === 'average' ? t('calendar.average', { metric: name }) : name,
      isPending,
      // A total of only the days that are served would read as the total of the week.
      locked: locked !== null && props.week[0]! < locked.before,
      text: value === null ? '–' : metricText(metric, value),
    }
  }),
)
</script>

<template>
  <div data-testid="calendar-week" class="flex min-w-0 flex-col gap-1">
    <p class="text-item-title">
      <span class="sr-only">{{ t('summary.metrics.duration') }}: </span>{{ time }}
    </p>
    <dl class="flex flex-col gap-1 text-xs">
      <div class="flex items-start justify-between gap-2">
        <dt class="truncate text-muted-foreground">{{ t('summary.metrics.activities') }}</dt>
        <dd class="font-medium text-foreground">{{ formatNumber(counted.length) }}</dd>
      </div>
      <div v-for="row in rows" :key="row.id" class="flex items-start justify-between gap-2">
        <dt class="flex min-w-0 gap-1 text-muted-foreground" :title="row.label">
          <component :is="row.icon" class="mt-0.5 size-3 shrink-0" aria-hidden="true" />
          <!-- The column of the narrowest wide screen has room for the icon only. -->
          <span class="min-w-0 lg:sr-only xl:not-sr-only">{{ row.label }}</span>
        </dt>
        <dd class="shrink-0 font-medium text-foreground">
          <Skeleton v-if="row.isPending" class="h-3 w-8" />
          <template v-else-if="row.locked">
            <Lock class="size-3 text-muted-foreground" aria-hidden="true" />
            <span class="sr-only">{{ t('calendar.locked') }}</span>
          </template>
          <template v-else>{{ row.text }}</template>
        </dd>
      </div>
    </dl>
  </div>
</template>
