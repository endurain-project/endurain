import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { useI18n } from 'vue-i18n'

import type { PeriodRange } from '@/utils/datetime'

import { useProfileQuery } from '@/features/auth/composables/useProfileQuery'
import { DAY_METRICS, type DayMetric, type DayMetricId } from '@/features/calendar/dayMetrics'
import { loadWindow } from '@/features/calendar/utils/calendarDays'
import {
  useFastingRangeQuery,
  useHealthChartRangeQueries,
} from '@/features/health/composables/useHealth'
import { useAccountLimitsQuery } from '@/features/profile/composables/useProfile'
import { useTrainingLoadQuery } from '@/features/training/composables/useTrainingLoad'
import { isoToZonedWallClock, shiftDays } from '@/utils/datetime'

/** The days the server leaves out of a metric. */
interface LockedDays {
  /** The first day that is served; every earlier one is left out. */
  before: string
  /** Why, for the reader. */
  message: string
}

/** A metric with its values over the days asked for. */
export interface DayMetricValues {
  metric: DayMetric
  isPending: boolean
  isError: boolean
  /** The value of each day that has one. */
  values: ReadonlyMap<string, number>
  locked: LockedDays | null
}

/**
 * Reads the metrics of a range of days. The metrics that are opt-in are read only when chosen.
 *
 * @param range - Reactive first and last day.
 * @param chosen - Reactive metrics the user picked.
 * @param today - Reactive `YYYY-MM-DD` today.
 * @returns `metrics`, each metric with its values in display order; `updating`, whether the training load is being
 *   worked out again after a change; and `retry`, which reads the failed ones again.
 */
export function useDayMetricValues(
  range: MaybeRefOrGetter<PeriodRange>,
  chosen: MaybeRefOrGetter<readonly DayMetricId[]>,
  today: MaybeRefOrGetter<string>,
) {
  const { t } = useI18n()

  const wanted = computed(() =>
    DAY_METRICS.filter((metric) => !metric.optIn || toValue(chosen).includes(metric.id)),
  )
  const charts = computed(() =>
    wanted.value.flatMap(({ source }) => (source.read === 'health' ? [source.chart] : [])),
  )
  const wantsFasting = computed(() => wanted.value.some(({ source }) => source.read === 'fasting'))

  const loadQuery = useTrainingLoadQuery(() => loadWindow(toValue(range), toValue(today)))
  const chartQueries = useHealthChartRangeQueries(charts, range)
  const fastingQuery = useFastingRangeQuery(range, wantsFasting)
  const profileQuery = useProfileQuery(wantsFasting)
  const limitsQuery = useAccountLimitsQuery()

  const trainingLocked = computed<LockedDays | null>(() => {
    const series = loadQuery.data.value
    if (!series || series.lockedDays === 0 || series.detailDays === null) return null
    return {
      before: shiftDays(series.startDate, series.lockedDays),
      message: t('activities.alerts.detailDays', { count: series.detailDays }, series.detailDays),
    }
  })
  const healthLocked = computed<LockedDays | null>(() => {
    const days = limitsQuery.data.value?.healthDetailDays ?? null
    if (days === null) return null
    return {
      before: shiftDays(toValue(today), -days),
      message: t('health.detailDays', { count: days }, days),
    }
  })

  /** The time fasted, on the day each fast started where the user lives. */
  const fastingValues = computed(() => {
    const timezone =
      profileQuery.data.value?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
    const values = new Map<string, number>()
    for (const fast of fastingQuery.data.value ?? []) {
      if (!fast.fastStartTime || fast.actualDurationSeconds === null) continue
      if (fast.status === 'cancelled') continue
      const day = isoToZonedWallClock(fast.fastStartTime, timezone)?.date
      if (day) values.set(day, (values.get(day) ?? 0) + fast.actualDurationSeconds)
    }
    return values
  })

  const chartValues = computed(
    () =>
      new Map(
        charts.value.map((chart, index) => [
          chart,
          new Map(
            chartQueries.value[index]?.data?.points.map((point) => [point.date, point.value]),
          ),
        ]),
      ),
  )

  /** Reads one metric's state from the query behind it. */
  function readMetric(metric: DayMetric): DayMetricValues {
    const { source } = metric
    if (source.read === 'training') {
      return {
        metric,
        isPending: loadQuery.isPending.value,
        isError: loadQuery.isError.value,
        values: new Map(loadQuery.data.value?.days.map((day) => [day.date, day[source.field]])),
        locked: trainingLocked.value,
      }
    }
    const query =
      source.read === 'fasting'
        ? {
            // Until the timezone is known, a fast may be on the wrong day.
            isPending: fastingQuery.isPending.value || profileQuery.isPending.value,
            isError: fastingQuery.isError.value,
          }
        : chartQueries.value[charts.value.indexOf(source.chart)]
    const values =
      source.read === 'fasting' ? fastingValues.value : chartValues.value.get(source.chart)
    // Without the limits, a day without a value may be one the server leaves out, and a week may lack such days.
    const isLimitUnknown = limitsQuery.isLoadingError.value
    return {
      metric,
      isPending: limitsQuery.isPending.value || (query?.isPending ?? true),
      isError: isLimitUnknown || (query?.isError ?? false),
      values: isLimitUnknown ? new Map() : (values ?? new Map()),
      locked: healthLocked.value,
    }
  }

  const metrics = computed(() => wanted.value.map(readMetric))
  const updating = computed(() => loadQuery.data.value?.updating ?? false)

  /** Reads the metrics that failed again. */
  function retry(): void {
    for (const query of chartQueries.value) {
      if (query.isError) void query.refetch()
    }
    if (loadQuery.isError.value) void loadQuery.refetch()
    if (fastingQuery.isError.value) void fastingQuery.refetch()
    if (limitsQuery.isLoadingError.value) void limitsQuery.refetch()
  }

  return { metrics, updating, retry }
}
