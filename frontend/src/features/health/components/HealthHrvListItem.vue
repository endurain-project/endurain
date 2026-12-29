<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

import type { HrvEntry } from '@/features/health/types'

import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { useHrvStatusLabel } from '@/features/health/composables/useHrvStatusLabel'
import { formatHrv } from '@/features/health/utils/healthFormat'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

const props = defineProps<{
  /** The night's HRV entry to render. */
  entry: HrvEntry
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { unitLabel } = useUnitFormat()
const { hrvStatusLabel } = useHrvStatusLabel()

/** Primary HRV string, or an em dash when the entry carries no value. */
const hrvLabel = computed(() =>
  props.entry.overnightHrv === null ? '—' : formatHrv(props.entry.overnightHrv, unitLabel),
)

const statusLabel = computed(() => hrvStatusLabel(props.entry.hrvStatus))

const dateLabel = computed(() => formatDate(props.entry.date, 'UTC'))
</script>

<template>
  <div class="px-4 py-3">
    <div class="flex min-w-0 items-center gap-2">
      <p class="text-item-title">{{ hrvLabel }}</p>
      <HealthSourceLabel
        v-if="entry.source !== 'manual'"
        class="text-hint"
        :provider="entry.source"
        :label="labelOf(entry.dataSourceId)"
      />
    </div>
    <p class="text-hint">{{ dateLabel }}</p>
    <p v-if="statusLabel !== null" class="text-hint">
      {{ t('health.sleep.detail.hrv') }}: {{ statusLabel }}
    </p>
  </div>
</template>
