<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { ChartLockedDays, ChartRenderOptions } from '@/composables/useChartProvider'
import type { BestEffort, RecordType } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

import { useMetricChart } from '@/composables/useMetricChart'
import { useUnitFormat } from '@/composables/useUnitFormat'
import {
  recordChartScale,
  recordKind,
  recordLabelKey,
  type RecordKind,
} from '@/features/activities/utils/records'
import { themeColor, type ThemeColorToken } from '@/lib/themeColor'

const props = defineProps<{
  /** The efforts to plot, oldest first. */
  efforts: BestEffort[]
  recordType: RecordType
  units: Units
  /** The time before them that is not served, if any. */
  locked?: ChartLockedDays
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { formatMetric } = useUnitFormat()

/** The line's colour token, as the activity's charts colour the same kind of value. */
const COLOR_TOKENS: Record<RecordKind, ThemeColorToken> = {
  fastestDistance: '--color-brand',
  bestPower: '--color-effort',
  longestDistance: '--color-info',
  mostElevation: '--color-goal',
}

/** Render options for the chart provider: one line of the record's value over the dates it was set on. */
const chartRender = computed<ChartRenderOptions>(() => {
  const scale = recordChartScale(props.recordType, props.units, formatMetric)
  return {
    kind: 'line',
    series: [
      {
        label: t(recordLabelKey(props.recordType)),
        data: props.efforts.map(scale.plot),
        color: themeColor(COLOR_TOKENS[recordKind(props.recordType)]),
      },
    ],
    labels: props.efforts.map((effort) => formatDate(effort.activityStartAt, effort.timezone)),
    locked: props.locked,
    valueFormat: scale.format,
  }
})

useMetricChart(chartRender)
</script>

<template>
  <!-- min-w-0 lets the canvas shrink inside the card on mobile. -->
  <div ref="chartContainer" class="relative h-56 w-full min-w-0" />
</template>
