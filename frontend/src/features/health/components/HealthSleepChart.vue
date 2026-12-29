<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ChartLockedDays, ChartRenderOptions } from '@/composables/useChartProvider'
import type { HealthChartSeries } from '@/features/health/types'

import { themeColor } from '@/lib/themeColor'
import HealthChartCard from '@/features/health/components/HealthChartCard.vue'
import { useMetricChart } from '@/composables/useMetricChart'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatHealthChartLabel, formatHoursMinutes } from '@/features/health/utils/healthFormat'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The metric aggregated over the selected interval, oldest bucket first. */
  series: HealthChartSeries
  /** The user's sleep target in seconds, drawn as a flat reference line. */
  targetSeconds: number | null
  /** The part of the interval that is not served, if any. */
  locked?: ChartLockedDays
}>()

const { t, locale } = useI18n()
const { formatDate } = useDateTimeFormat()
const { duration } = useUnitFormat()

const SLEEP_COLOR = themeColor('--color-brand-mid')
const TARGET_COLOR = themeColor('--color-goal')

/** Rounds seconds to one-decimal hours for a readable y-axis. */
function toHours(seconds: number): number {
  return Math.round((seconds / 3600) * 10) / 10
}

/** Render options for the chart provider: a sleep line plus an optional target line. */
const chartRender = computed<ChartRenderOptions>(() => {
  const labels = props.series.points.map((point) =>
    formatHealthChartLabel(point.date, props.series.bucket, locale.value, formatDate),
  )
  const data = props.series.points.map((point) => toHours(point.value))
  const series: ChartRenderOptions['series'] = [
    { label: t('health.sleep.chartSleepSeries'), data, color: SLEEP_COLOR },
  ]
  if (props.targetSeconds !== null && props.targetSeconds > 0 && labels.length > 0) {
    const target = toHours(props.targetSeconds)
    series.push({
      label: t('health.sleep.chartTargetSeries'),
      data: labels.map(() => target),
      color: TARGET_COLOR,
      dashed: true,
    })
  }
  return {
    kind: 'bar',
    series,
    labels,
    locked: props.locked,
    valueFormat: (value) => formatHoursMinutes(value * 3600, duration),
  }
})

useMetricChart(chartRender)
</script>

<template>
  <HealthChartCard
    :title="t('health.sleep.chartTitle')"
    :accent-color="SLEEP_COLOR"
    :bucket="series.bucket"
  >
    <!-- min-w-0 lets the canvas shrink inside the grid on mobile. -->
    <div ref="chartContainer" class="relative h-56 w-full min-w-0" />
  </HealthChartCard>
</template>
