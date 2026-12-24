<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ChartRenderOptions } from '@/composables/useChartProvider'
import type { TrainingLoadDay } from '@/features/training/types'

import { Card } from '@/components/ui/card'
import { LockedPlaceholder } from '@/components/ui/locked-placeholder'
import { themeColor } from '@/lib/themeColor'
import { useMetricChart } from '@/composables/useMetricChart'
import { formatMediumDate } from '@/utils/datetime'
import { formatNumber } from '@/utils/formatNumber'

const props = withDefaults(
  defineProps<{
    /** The days to plot, oldest first. */
    days: TrainingLoadDay[]
    /** How many days before them are not served; a placeholder takes their share of the width. */
    lockedDays?: number
    /** `curve` draws fitness, fatigue and form as lines; `daily` draws each day's load as bars. */
    variant: 'curve' | 'daily'
  }>(),
  { lockedDays: 0 },
)

const { t, locale } = useI18n()

const FITNESS_COLOR = themeColor('--color-brand-mid')
const FATIGUE_COLOR = themeColor('--color-hr')
const FORM_COLOR = themeColor('--color-info')
const LOAD_COLOR = themeColor('--color-effort')

const oneDecimal = { maximumFractionDigits: 1 }

/** The width of the placeholder: the share of the window's days that are not served. */
const lockedWidth = computed(
  () => `${(100 * props.lockedDays) / (props.lockedDays + props.days.length)}%`,
)

/** Render options for the chart provider: the curve lines, or the daily load bars. */
const chartRender = computed<ChartRenderOptions>(() => {
  const labels = props.days.map((day) => formatMediumDate(day.date, locale.value, 'UTC'))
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
    <div class="flex">
      <!-- Capped, so that over a long window the days it draws stay readable. -->
      <LockedPlaceholder
        v-if="lockedDays > 0"
        :shape="variant === 'daily' ? 'bars' : 'curve'"
        class="h-56 max-w-1/2 shrink-0 sm:max-w-2/3"
        :style="{ width: lockedWidth }"
      />
      <!-- min-w-0 lets the canvas shrink inside the grid on mobile. -->
      <div ref="chartContainer" class="relative h-56 min-w-0 flex-1" />
    </div>
  </Card>
</template>
