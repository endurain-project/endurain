<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ChartLockedDays, ChartRenderOptions } from '@/composables/useChartProvider'
import type { TrainingLoadDay } from '@/features/training/types'

import { Card } from '@/components/ui/card'
import { themeColor } from '@/lib/themeColor'
import { useMetricChart } from '@/composables/useMetricChart'
import { formatNumber } from '@/utils/formatNumber'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The days to plot, oldest first. */
  days: TrainingLoadDay[]
  /** The part of the window before them that is not served, if any. */
  locked?: ChartLockedDays
  /** `curve` draws fitness, fatigue and form as lines; `daily` draws each day's load as bars. */
  variant: 'curve' | 'daily'
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()

const FITNESS_COLOR = themeColor('--color-brand-mid')
const FATIGUE_COLOR = themeColor('--color-hr')
const FORM_COLOR = themeColor('--color-info')
const LOAD_COLOR = themeColor('--color-effort')

const oneDecimal = { maximumFractionDigits: 1 }

/** Render options for the chart provider: the curve lines, or the daily load bars. */
const chartRender = computed<ChartRenderOptions>(() => {
  const labels = props.days.map((day) => formatDate(day.date, 'UTC'))
  const valueFormat = (value: number) => formatNumber(value, oneDecimal)
  if (props.variant === 'daily') {
    return {
      kind: 'bar',
      series: [
        {
          label: t('training.load.dailyLoad'),
          data: props.days.map((day) => day.load),
          color: LOAD_COLOR,
        },
      ],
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
  <Card class="flex min-w-0 flex-col gap-3">
    <h3 class="text-card-heading">
      {{ variant === 'daily' ? t('training.load.dailyTitle') : t('training.load.curveTitle') }}
    </h3>
    <!-- min-w-0 lets the canvas shrink inside the grid on mobile. -->
    <div ref="chartContainer" class="relative h-56 w-full min-w-0" />
  </Card>
</template>
