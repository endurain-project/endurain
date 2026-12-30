<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ActivitySummary } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { DayMetricValues } from '@/features/calendar/composables/useDayMetricValues'

import { Card } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import CalendarActivityRow from '@/features/calendar/components/CalendarActivityRow.vue'
import { useDayMetricFormat } from '@/features/calendar/composables/useDayMetricFormat'
import { parseIsoDate } from '@/utils/datetime'

/** The selected day in full: every activity and every metric. */
const props = defineProps<{
  /** The day as `YYYY-MM-DD`. */
  day: string
  activities: readonly ActivitySummary[]
  /** The training load of each activity that has one, by activity id. */
  loads: ReadonlyMap<string, number | null>
  metrics: readonly DayMetricValues[]
  units: Units
}>()

const { t, locale } = useI18n()
const { metricLabel, metricValue } = useDayMetricFormat()

const title = computed(() =>
  new Intl.DateTimeFormat(locale.value, {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
    timeZone: 'UTC',
  }).format(parseIsoDate(props.day)),
)

const isLocked = ({ locked }: DayMetricValues) => locked !== null && props.day < locked.before

/** The metrics that are served for the day; the notes below stand for the others. */
const tiles = computed(() =>
  props.metrics
    .filter((entry) => !isLocked(entry))
    .map(({ metric, values, isPending }) => {
      const value = values.get(props.day)
      return {
        id: metric.id,
        label: metricLabel(metric),
        isPending,
        text: value === undefined ? { value: '–', unit: '' } : metricValue(metric, value),
      }
    }),
)
const notes = computed(() => [
  ...new Set(props.metrics.filter(isLocked).map(({ locked }) => locked!.message)),
])
</script>

<template>
  <Card
    class="grid gap-4 lg:grid-cols-3"
    data-testid="calendar-day-panel"
    role="region"
    :aria-label="title"
  >
    <div class="flex flex-col gap-3">
      <h2 class="text-section-heading" aria-live="polite">{{ title }}</h2>
      <ul v-if="activities.length" class="flex flex-col gap-3">
        <CalendarActivityRow
          v-for="activity in activities"
          :key="activity.id"
          :activity="activity"
          :load="loads.get(activity.id) ?? null"
          :units="units"
        />
      </ul>
      <p v-else class="text-body">{{ t('calendar.noActivities') }}</p>
    </div>

    <div
      class="flex flex-col gap-3 border-t border-border pt-4 lg:col-span-2 lg:border-t-0 lg:pt-0"
    >
      <dl v-if="tiles.length" class="grid grid-cols-3 gap-3 lg:grid-cols-5">
        <div v-for="tile in tiles" :key="tile.id" class="min-w-0">
          <dt class="truncate text-hint" :title="tile.label">{{ tile.label }}</dt>
          <dd class="text-section-heading">
            <Skeleton v-if="tile.isPending" class="h-6 w-12" />
            <template v-else>
              {{ tile.text.value }}
              <span v-if="tile.text.unit" class="text-hint">{{ tile.text.unit }}</span>
            </template>
          </dd>
        </div>
      </dl>
      <p v-for="note in notes" :key="note" class="text-hint">{{ note }}</p>
    </div>
  </Card>
</template>
