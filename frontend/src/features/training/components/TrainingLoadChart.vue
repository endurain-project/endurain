<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type {
  ChartLockedDays,
  ChartRenderOptions,
  ChartSeries,
} from '@/composables/useChartProvider'
import type { TrainingLoadDay } from '@/features/training/types'

import { ACTIVITY_BADGE_TYPES, activitySeriesColors } from '@/components/ui/activity-type-badge'
import { SectionCard } from '@/components/ui/section-card'
import { themeColor } from '@/lib/themeColor'
import { useMetricChart } from '@/composables/useMetricChart'
import { useTheme } from '@/composables/useTheme'
import { formatNumber } from '@/utils/formatNumber'
import { activityBadgeCategory } from '@/features/activities/utils/activityType'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The days to plot, oldest first. */
  days: TrainingLoadDay[]
  /** The part of the window before them that is not served, if any. */
  locked?: ChartLockedDays
  /** `curve` draws fitness, fatigue and form as lines; `daily` draws each day's load as bars by sport. */
  variant: 'curve' | 'daily'
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { theme } = useTheme()

const FITNESS_COLOR = themeColor('--color-brand-mid')
const FATIGUE_COLOR = themeColor('--color-hr')
const FORM_COLOR = themeColor('--color-info')
const LOAD_COLOR = themeColor('--color-effort')

const oneDecimal = { maximumFractionDigits: 1 }

/** The daily load of each sport with a load in the window, in the order of the badges. */
const sportSeries = computed<ChartSeries[]>(() => {
  // Some sport colours have a value per theme, so they are read again when it switches.
  void theme.value
  const colors = activitySeriesColors()
  return ACTIVITY_BADGE_TYPES.map((category) => ({
    label: t(`activities.globalMap.legend.${category}`),
    data: props.days.map((day) =>
      day.byType
        .filter((part) => activityBadgeCategory(part.activityType) === category)
        .reduce((sum, part) => sum + part.load, 0),
    ),
    color: colors[category],
  })).filter((series) => series.data.some((load) => load > 0))
})

/** Render options for the chart provider: the curve lines, or the daily load bars. */
const chartRender = computed<ChartRenderOptions>(() => {
  const labels = props.days.map((day) => formatDate(day.date, 'UTC'))
  const valueFormat = (value: number) => formatNumber(value, oneDecimal)
  if (props.variant === 'daily') {
    const total = t('training.load.dailyLoad')
    return {
      kind: 'bar',
      // Without a series the chart would lose its axis and the shape of the days that are left out.
      series:
        sportSeries.value.length > 0
          ? sportSeries.value
          : [{ label: total, data: props.days.map((day) => day.load), color: LOAD_COLOR }],
      // The sum of a single series would repeat its value in the tooltip.
      stackedTotal: sportSeries.value.length > 1 ? total : undefined,
      labels,
      locked: props.locked,
      valueFormat,
    }
  }
  return {
    kind: 'line',
    series: [
      {
        label: t('training.load.fitness'),
        data: props.days.map((day) => day.fitness),
        color: FITNESS_COLOR,
      },
      {
        label: t('training.load.fatigue'),
        data: props.days.map((day) => day.fatigue),
        color: FATIGUE_COLOR,
      },
      {
        label: t('training.load.form'),
        data: props.days.map((day) => day.form),
        color: FORM_COLOR,
      },
    ],
    labels,
    locked: props.locked,
    valueFormat,
  }
})

useMetricChart(chartRender)
</script>

<template>
  <SectionCard
    class="min-w-0"
    :title="variant === 'daily' ? t('training.load.dailyTitle') : t('training.load.curveTitle')"
  >
    <!-- min-w-0 lets the canvas shrink inside the grid on mobile. -->
    <div ref="chartContainer" class="relative h-56 w-full min-w-0" />
  </SectionCard>
</template>
