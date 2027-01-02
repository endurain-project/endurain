<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { TrainingLoadTrend, TrainingWeekLoad } from '@/features/training/types'

import { Card } from '@/components/ui/card'
import { MetricPill } from '@/components/ui/metric-pill'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatNumber } from '@/utils/formatNumber'

const props = defineProps<{
  /** The last 7 days against the weeks before them. */
  week: TrainingWeekLoad
  /** The 4-week trend of the average daily load. */
  trend: TrainingLoadTrend
  /** How far back the account sees detail, shown in place of the numbers that are not served. */
  lockedMessage?: string
}>()

const { t } = useI18n()
const { percent } = useUnitFormat()

const weekTile = computed(() => {
  const { load, changePercent } = props.week
  if (load === null) {
    return { value: '–', hint: props.lockedMessage }
  }
  return changePercent === null
    ? { value: formatNumber(load) }
    : {
        value: percent(changePercent, 0, true),
        hint: t('training.load.weekHint', { load: formatNumber(load) }),
      }
})

const trendTile = computed(() => {
  const { detailLocked, changePercent, averageLoad } = props.trend
  return changePercent === null || averageLoad === null
    ? { value: '–', hint: detailLocked ? props.lockedMessage : undefined }
    : {
        value: percent(changePercent, 0, true),
        hint: t('training.load.trendHint', { load: formatNumber(averageLoad) }),
      }
})

/** The bars of the previous weeks and of the last 7 days, on one scale from zero; `null` with no week to compare. */
const bars = computed(() => {
  const { load, previousLoads } = props.week
  if (load === null || previousLoads === null || previousLoads.length === 0) {
    return null
  }
  const highest = Math.max(load, ...previousLoads)
  const bar = (value: number) => ({
    load: formatNumber(value),
    height: `${highest > 0 ? (value / highest) * 100 : 0}%`,
  })
  return { previous: previousLoads.map(bar), current: bar(load) }
})
</script>

<template>
  <Card class="grid grid-cols-1 gap-3 sm:grid-cols-2" data-testid="training-load-recent">
    <div class="min-w-0" data-testid="training-load-recent-week">
      <MetricPill :label="t('training.load.week')" v-bind="weekTile" />
      <div v-if="bars" class="mt-3 grid grid-cols-6" data-testid="training-load-week-bars">
        <div class="col-span-4" data-testid="training-load-week-previous">
          <!-- Packed to the right: a week that does not count leaves its place empty on the left. -->
          <ol class="flex justify-end" :aria-label="t('training.load.weekPrevious')">
            <li
              v-for="(bar, index) in bars.previous"
              :key="index"
              class="relative mt-5 h-20 w-1/4 shrink-0"
            >
              <span
                class="absolute inset-x-0 pb-1 text-center text-micro leading-none text-muted-foreground tabular-nums"
                :style="{ bottom: bar.height }"
              >
                {{ bar.load }}
              </span>
              <span
                class="absolute inset-x-0 bottom-0 mx-auto min-h-0.5 w-8 rounded-t-sm bg-muted-foreground"
                :style="{ height: bar.height }"
                aria-hidden="true"
              />
            </li>
          </ol>
          <span class="mt-2 block px-1 text-center text-hint" aria-hidden="true">
            {{ t('training.load.weekPrevious') }}
          </span>
        </div>
        <div
          class="col-span-2"
          role="group"
          :aria-label="t('training.load.week')"
          data-testid="training-load-week-current"
        >
          <div class="relative mt-5 h-20">
            <span
              class="absolute inset-x-0 pb-1 text-center text-micro leading-none font-medium text-foreground tabular-nums"
              :style="{ bottom: bars.current.height }"
            >
              {{ bars.current.load }}
            </span>
            <span
              class="absolute inset-x-0 bottom-0 mx-auto min-h-0.5 w-8 rounded-t-sm bg-brand"
              :style="{ height: bars.current.height }"
              aria-hidden="true"
            />
          </div>
          <span class="mt-2 block px-1 text-center text-hint" aria-hidden="true">
            {{ t('training.load.week') }}
          </span>
        </div>
      </div>
    </div>
    <div class="min-w-0" data-testid="training-load-recent-trend">
      <MetricPill :label="t('training.load.trend')" v-bind="trendTile" />
    </div>
  </Card>
</template>
