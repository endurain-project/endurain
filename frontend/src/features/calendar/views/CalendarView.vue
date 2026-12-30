<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'

import type { DayMetricId } from '@/features/calendar/dayMetrics'

import PeriodStepper from '@/components/PeriodStepper.vue'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { Input } from '@/components/ui/input'
import {
  parseIsoDateQuery,
  parseMonthQuery,
  useRouteQueryReplacement,
} from '@/composables/useRouteQuery'
import { useActivitiesInRangeQuery } from '@/features/activities/composables/useActivities'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import CalendarDayCell from '@/features/calendar/components/CalendarDayCell.vue'
import CalendarDayPanel from '@/features/calendar/components/CalendarDayPanel.vue'
import CalendarMetricPicker from '@/features/calendar/components/CalendarMetricPicker.vue'
import CalendarWeekTotals from '@/features/calendar/components/CalendarWeekTotals.vue'
import {
  MAX_SHOWN_METRICS,
  useCalendarMetrics,
} from '@/features/calendar/composables/useCalendarMetrics'
import { useDayMetricFormat } from '@/features/calendar/composables/useDayMetricFormat'
import { useDayMetricValues } from '@/features/calendar/composables/useDayMetricValues'
import { calendarWeeks, groupByDay } from '@/features/calendar/utils/calendarDays'
import { useActivityTrainingLoadsQuery } from '@/features/training/composables/useTrainingLoad'
import {
  currentMonth,
  monthLabel,
  monthStart,
  parseIsoDate,
  shiftMonths,
  todayIsoDate,
} from '@/utils/datetime'

/** A month of the user's own activities with their training and health metrics, day by day. */
const { t, locale } = useI18n()
const route = useRoute()
const { data: currentUser } = useCurrentUser()
const { metricLabel } = useDayMetricFormat()

const units = computed(() => currentUser.value?.units ?? 'metric')
const firstDayOfWeek = computed(() => currentUser.value?.firstDayOfWeek ?? 'monday')

const today = todayIsoDate()
const maxMonth = currentMonth()

// The month input can be cleared or typed past its maximum, so the calendar follows the last month it can show.
const month = ref(earliest(parseMonthQuery(route.query.month, maxMonth)))
const pickedDay = ref(parseIsoDateQuery(route.query.day))

/** Keeps a month from going past the current one. */
function earliest(value: string): string {
  return value > maxMonth ? maxMonth : value
}

const monthModel = computed<string>({
  get: () => month.value,
  set: (value) => {
    month.value = earliest(parseMonthQuery(value, month.value))
  },
})

const weeks = computed(() => calendarWeeks(month.value, firstDayOfWeek.value))
const range = computed(() => {
  const days = weeks.value.flat()
  return { startDate: days[0]!, endDate: days[days.length - 1]! }
})

/** The day picked while the month shows it, else today, else the first of the month. */
const selectedDay = computed(() => {
  const { startDate, endDate } = range.value
  if (pickedDay.value >= startDate && pickedDay.value <= endDate) return pickedDay.value
  return month.value === maxMonth ? today : monthStart(month.value)
})
const selectedWeek = computed(
  () => weeks.value.find((week) => week.includes(selectedDay.value)) ?? [],
)

useRouteQueryReplacement(computed(() => ({ month: month.value, day: selectedDay.value })))

const { shown, focused } = useCalendarMetrics()
const activitiesQuery = useActivitiesInRangeQuery(range)
const activitiesByDay = computed(() => groupByDay(activitiesQuery.data.value ?? []))
const activityLoadsQuery = useActivityTrainingLoadsQuery(range)
const activityLoads = computed(
  () => new Map(activityLoadsQuery.data.value?.map(({ activityId, load }) => [activityId, load])),
)
const { metrics, updating, retry } = useDayMetricValues(
  range,
  () => [...shown.value, focused.value],
  today,
)

const shownMetrics = computed(() =>
  metrics.value.filter(({ metric }) => shown.value.includes(metric.id)),
)
const focusedMetric = computed(() =>
  metrics.value.find(({ metric }) => metric.id === focused.value),
)
const focusedMax = computed(() => Math.max(0, ...(focusedMetric.value?.values.values() ?? [])))
const failedMetrics = computed(() =>
  metrics.value
    .filter(({ isError }) => isError)
    .map(({ metric }) => metricLabel(metric))
    .join(t('training.load.listSeparator')),
)

const weekdays = computed(() => {
  const short = new Intl.DateTimeFormat(locale.value, { weekday: 'short', timeZone: 'UTC' })
  return weeks.value[0]!.map((day) => short.format(parseIsoDate(day)))
})

/** Turns a metric of the day cells on or off. */
function toggleShown(id: DayMetricId): void {
  shown.value = shown.value.includes(id)
    ? shown.value.filter((other) => other !== id)
    : [...shown.value, id]
}

/** Goes back to the current month, on today. */
function goToToday(): void {
  month.value = maxMonth
  pickedDay.value = today
}
</script>

<template>
  <section class="flex flex-col gap-3">
    <header class="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
      <div class="flex flex-col gap-1">
        <h1 class="text-page-title">{{ t('calendar.title') }}</h1>
        <p class="text-body">{{ t('calendar.subtitle') }}</p>
      </div>
      <div class="flex flex-wrap items-end gap-2">
        <PeriodStepper
          :at-latest="month >= maxMonth"
          @previous="month = shiftMonths(month, -1)"
          @next="month = shiftMonths(month, 1)"
        >
          <Input
            v-model="monthModel"
            type="month"
            :max="maxMonth"
            class="w-44 lg:h-9"
            :aria-label="t('summary.period.picker')"
          />
        </PeriodStepper>
        <Button variant="outline" @click="goToToday">{{ t('calendar.today') }}</Button>
      </div>
    </header>

    <div class="hidden flex-wrap items-center gap-2 lg:flex">
      <p class="text-body">
        {{ t('calendar.shown', { count: shown.length, max: MAX_SHOWN_METRICS }) }}
      </p>
      <CalendarMetricPicker
        data-testid="calendar-metrics"
        class="flex-wrap"
        :label="t('calendar.shown', { count: shown.length, max: MAX_SHOWN_METRICS })"
        :active="shown"
        :full="shown.length >= MAX_SHOWN_METRICS"
        @toggle="toggleShown"
      />
    </div>
    <CalendarMetricPicker
      data-testid="calendar-metric"
      class="-mx-3 overflow-x-auto px-3 py-1 lg:hidden"
      :label="t('calendar.metric')"
      :active="[focused]"
      :full="false"
      @toggle="focused = $event"
    />

    <Card v-if="activitiesQuery.isError.value">
      <ErrorState :title="t('calendar.error.title')" :description="t('calendar.error.description')">
        <template #action>
          <Button variant="outline" size="sm" @click="activitiesQuery.refetch()">
            {{ t('app.error.retry') }}
          </Button>
        </template>
      </ErrorState>
    </Card>

    <template v-else>
      <Alert
        v-if="failedMetrics"
        kind="error"
        class="flex items-center gap-3"
        data-testid="calendar-metrics-error"
      >
        <span class="flex-1">{{ t('calendar.metricsError', { metrics: failedMetrics }) }}</span>
        <Button variant="outline" size="sm" @click="retry">{{ t('app.error.retry') }}</Button>
      </Alert>
      <p v-if="updating" class="text-hint" role="status">{{ t('training.load.updating') }}</p>

      <Card
        padding="none"
        class="overflow-hidden"
        role="group"
        :aria-label="monthLabel(monthStart(month), locale)"
        :aria-busy="activitiesQuery.isPending.value"
      >
        <div
          class="grid grid-cols-7 text-center text-xs font-medium text-muted-foreground lg:grid-cols-8 lg:text-start"
          aria-hidden="true"
        >
          <span
            v-for="weekday in weekdays"
            :key="weekday"
            class="truncate border-l border-border px-1 py-2 first:border-l-0 lg:px-3"
          >
            {{ weekday }}
          </span>
          <span class="hidden border-l border-border px-3 py-2 lg:block">
            {{ t('calendar.week') }}
          </span>
        </div>
        <div v-for="week in weeks" :key="week[0]" class="grid grid-cols-7 lg:grid-cols-8">
          <CalendarDayCell
            v-for="day in week"
            :key="day"
            :day="day"
            :activities="activitiesByDay.get(day) ?? []"
            :metrics="shownMetrics"
            :focused="focusedMetric"
            :focused-max="focusedMax"
            :in-month="day.startsWith(month)"
            :today="today"
            :selected="day === selectedDay"
            @select="pickedDay = day"
          />
          <CalendarWeekTotals
            class="hidden border-t border-l border-border p-3 lg:flex"
            :week="week"
            :days="activitiesByDay"
            :metrics="shownMetrics"
          />
        </div>
      </Card>

      <CalendarDayPanel
        :day="selectedDay"
        :activities="activitiesByDay.get(selectedDay) ?? []"
        :loads="activityLoads"
        :metrics="metrics"
        :units="units"
      />
      <Card class="flex flex-col gap-2 lg:hidden">
        <h2 class="text-section-heading">{{ t('calendar.week') }}</h2>
        <CalendarWeekTotals :week="selectedWeek" :days="activitiesByDay" :metrics="metrics" />
      </Card>
    </template>
  </section>
</template>
