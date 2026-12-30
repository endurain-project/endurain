<script setup lang="ts">
import { computed } from 'vue'

import type { RestingHeartRateEntry } from '@/features/health/types'

import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatRestingHeartRate } from '@/features/health/utils/healthFormat'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The resting-heart-rate entry to render. */
  entry: RestingHeartRateEntry
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
}>()

const { formatDate } = useDateTimeFormat()
const { unitLabel } = useUnitFormat()

/** Primary heart-rate string, or an em dash when the entry carries no value. */
const rhrLabel = computed(() =>
  props.entry.restingHeartRate === null
    ? '—'
    : formatRestingHeartRate(props.entry.restingHeartRate, unitLabel),
)

const dateLabel = computed(() => formatDate(props.entry.date, 'UTC'))
</script>

<template>
  <div class="px-4 py-3">
    <div class="flex min-w-0 items-center gap-2">
      <p class="text-item-title">{{ rhrLabel }}</p>
      <HealthSourceLabel
        v-if="entry.source !== 'manual'"
        class="text-hint"
        :provider="entry.source"
        :label="labelOf(entry.dataSourceId)"
      />
    </div>
    <p class="text-hint">{{ dateLabel }}</p>
  </div>
</template>
