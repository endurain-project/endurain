<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { TrainingLoadDay } from '@/features/training/types'

import { Card } from '@/components/ui/card'
import { MetricPill } from '@/components/ui/metric-pill'
import { formatNumber } from '@/utils/formatNumber'

const props = defineProps<{
  /** The last day of the series: the numbers the tiles show. */
  day: TrainingLoadDay
}>()

const { t } = useI18n()

/** Form is the balance going into the day: positive is fresh, negative is carrying fatigue. */
const formAccent = computed(() => {
  if (props.day.form > 0) {
    return 'goal'
  }
  return props.day.form < 0 ? 'effort' : 'ink'
})

const oneDecimal = { maximumFractionDigits: 1 }

/** The form with an explicit plus sign when positive. */
const formValue = computed(
  () => `${props.day.form > 0 ? '+' : ''}${formatNumber(props.day.form, oneDecimal)}`,
)
</script>

<template>
  <Card class="grid grid-cols-1 gap-3 sm:grid-cols-3" data-testid="training-load-summary">
    <MetricPill
      :label="t('training.load.fitness')"
      :value="formatNumber(day.fitness, oneDecimal)"
      :hint="t('training.load.fitnessHint')"
      accent="brand"
    />
    <MetricPill
      :label="t('training.load.fatigue')"
      :value="formatNumber(day.fatigue, oneDecimal)"
      :hint="t('training.load.fatigueHint')"
      accent="hr"
    />
    <MetricPill
      :label="t('training.load.form')"
      :value="formValue"
      :hint="t('training.load.formHint')"
      :accent="formAccent"
    />
  </Card>
</template>
