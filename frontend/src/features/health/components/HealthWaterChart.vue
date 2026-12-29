<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { UnitKey } from '@/i18n'
import type { ChartLockedDays, ChartRenderOptions } from '@/composables/useChartProvider'
import type { Schemas } from '@/types'
import type { HealthChartSeries } from '@/features/health/types'

import { useUnitFormat } from '@/composables/useUnitFormat'
import { themeColor } from '@/lib/themeColor'
import { formatFixed, formatNumber } from '@/utils/formatNumber'
import { mlToFlOz } from '@/utils/units'
import HealthChartCard from '@/features/health/components/HealthChartCard.vue'
import { useMetricChart } from '@/composables/useMetricChart'
import { formatHealthChartLabel } from '@/features/health/utils/healthFormat'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The metric aggregated over the selected interval, oldest bucket first. */
  series: HealthChartSeries
  /** The user's water target in millilitres, drawn as a flat reference line. */
  targetMl: number | null
  /** The viewer's measurement system, controlling the displayed unit. */
  units: Schemas['Units']
  /** The part of the interval that is not served, if any. */
  locked?: ChartLockedDays
}>()

const { t, locale } = useI18n()
const { formatDate } = useDateTimeFormat()
const { unitLabel } = useUnitFormat()

const WATER_COLOR = themeColor('--color-brand-mid')
const TARGET_COLOR = themeColor('--color-goal')

/** Whether the viewer reads volumes in US fluid ounces rather than millilitres. */
const isImperial = computed(() => props.units === 'imperial')

/** Converts a stored millilitre value into the viewer's display unit. */
function toDisplay(ml: number): number {
  return isImperial.value ? mlToFlOz(ml) : ml
}

/** Rounds a display value: one decimal for fluid ounces, whole millilitres otherwise. */
function roundDisplay(value: number): number {
  return isImperial.value ? Math.round(value * 10) / 10 : Math.round(value)
}

/** Unit suffix shown on the y-axis ticks and tooltip. */
const unitKey = computed<UnitKey>(() => (isImperial.value ? 'flOz' : 'ml'))

/** Render options for the chart provider: a water line plus an optional target line. */
const chartRender = computed<ChartRenderOptions>(() => {
  const labels = props.series.points.map((point) =>
    formatHealthChartLabel(point.date, props.series.bucket, locale.value, formatDate),
  )
  const data = props.series.points.map((point) => roundDisplay(toDisplay(point.value)))
  const series: ChartRenderOptions['series'] = [
    { label: t('health.water.chartWaterSeries'), data, color: WATER_COLOR },
  ]
  if (props.targetMl !== null && labels.length > 0) {
    const target = roundDisplay(toDisplay(props.targetMl))
    series.push({
      label: t('health.water.chartTargetSeries'),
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
    valueFormat: (value) =>
      `${isImperial.value ? formatFixed(value, 1) : formatNumber(value)} ${unitLabel(unitKey.value)}`,
  }
})

useMetricChart(chartRender)
</script>

<template>
  <HealthChartCard
    :title="t('health.water.chartTitle')"
    :accent-color="WATER_COLOR"
    :bucket="series.bucket"
  >
    <!-- min-w-0 lets the canvas shrink inside the grid on mobile. -->
    <div ref="chartContainer" class="relative h-56 w-full min-w-0" />
  </HealthChartCard>
</template>
