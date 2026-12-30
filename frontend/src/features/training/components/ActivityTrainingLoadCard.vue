<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'

import type { ActivityTrainingLoad } from '@/features/training/types'
import type { Schemas } from '@/types'

import { Card } from '@/components/ui/card'
import { LockedPlaceholder } from '@/components/ui/locked-placeholder'
import { MetricPill } from '@/components/ui/metric-pill'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatFixed, formatNumber } from '@/utils/formatNumber'
import { ESTIMATED_LOAD_METHODS } from '@/features/training/constants'
import { formatThresholdValue } from '@/features/training/utils/thresholdFormat'

const props = defineProps<{
  /** The activity's load as the owner reads it. */
  load: ActivityTrainingLoad
  /** The viewer's measurement system, used for the threshold display. */
  units: Schemas['Units']
  /** Why the load is not served, shown over a placeholder in its place. */
  lockedMessage?: string
}>()

const { t } = useI18n()
const { formatMetric } = useUnitFormat()

const hasLoad = computed(() => props.load.load !== null)
const missing = computed(() => props.load.missingThresholds.length > 0)
const isVisible = computed(() => hasLoad.value || missing.value || !!props.lockedMessage)
const isEstimate = computed(() => {
  const method = props.load.method
  return method !== null && ESTIMATED_LOAD_METHODS.includes(method)
})

/** The threshold the load was measured against, e.g. "From FTP 250 W, entered". */
const thresholdLine = computed(() => {
  const threshold = props.load.threshold
  if (!threshold) {
    return null
  }
  return t('training.load.thresholdLine', {
    metric: t(`training.load.metricShort.${threshold.metric}`),
    value: formatMetric(formatThresholdValue(threshold.metric, threshold.value, props.units)),
    source: t(`training.load.thresholdSource.${threshold.source}`),
  })
})

/** The thresholds that would give the activity a measured load, joined by the locale's separator. */
const missingList = computed(() =>
  props.load.missingThresholds
    .map((metric) => t(`training.load.metricShort.${metric}`))
    .join(t('training.load.listSeparator')),
)
</script>

<template>
  <Card v-if="isVisible" class="flex flex-col gap-3" data-testid="activity-training-load">
    <h2 class="text-card-heading">{{ t('training.load.activityTitle') }}</h2>
    <LockedPlaceholder v-if="lockedMessage" shape="curve" :message="lockedMessage" class="h-28" />
    <template v-if="load.load !== null">
      <div class="flex flex-wrap gap-6">
        <MetricPill
          :label="t('training.load.load')"
          :value="formatNumber(load.load, { maximumFractionDigits: 1 })"
          :hint="t('training.load.loadHint')"
          accent="effort"
        />
        <MetricPill
          v-if="load.intensityFactor !== null"
          :label="t('training.load.intensityFactor')"
          :value="formatFixed(load.intensityFactor, 2)"
        />
        <MetricPill
          v-if="load.method"
          :label="t('training.load.methodLabel')"
          :value="t(`training.load.method.${load.method}`)"
        />
      </div>
      <p v-if="thresholdLine" class="text-body" data-testid="training-load-threshold">
        {{ thresholdLine }}
      </p>
    </template>
    <p v-if="missing" class="text-body" data-testid="training-load-missing">
      {{
        t(hasLoad ? 'training.load.estimated' : 'training.load.missing', {
          thresholds: missingList,
        })
      }}
      <RouterLink
        :to="{ name: 'training-thresholds' }"
        class="font-medium text-foreground underline"
      >
        {{ t('training.load.missingLink') }}
      </RouterLink>
    </p>
    <p v-else-if="isEstimate" class="text-body" data-testid="training-load-estimate">
      {{ t('training.load.estimate') }}
    </p>
  </Card>
</template>
