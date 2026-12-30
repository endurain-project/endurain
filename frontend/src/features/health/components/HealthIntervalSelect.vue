<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { HealthInterval } from '@/features/health/types'

import { Select } from '@/components/ui/select'

/** The time range of a health page, above everything it changes: the chart and the history. */
const interval = defineModel<HealthInterval>({ required: true })

const { t } = useI18n()

/** Selectable time ranges, in display order. */
const INTERVAL_OPTIONS: HealthInterval[] = [
  'last_7_days',
  'last_30_days',
  'last_90_days',
  'last_year',
  'all_time',
]
</script>

<template>
  <Select
    v-model="interval"
    class="w-full self-end sm:w-36"
    :aria-label="t('health.interval.label')"
  >
    <option v-for="option in INTERVAL_OPTIONS" :key="option" :value="option">
      {{ t(`health.interval.${option}`) }}
    </option>
  </Select>
</template>
