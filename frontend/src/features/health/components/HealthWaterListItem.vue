<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { Schemas } from '@/types'
import type { HealthDay, WaterEntry } from '@/features/health/types'

import HealthDayListItem from '@/features/health/components/HealthDayListItem.vue'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatWater } from '@/features/health/utils/healthFormat'

defineProps<{
  /** The day to render: its first record is the one used for the day. */
  day: HealthDay<WaterEntry>
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
  /** The viewer's measurement system. */
  units: Schemas['Units']
}>()
const emit = defineEmits<{ edit: [entry: WaterEntry]; delete: [entry: WaterEntry] }>()

const { t } = useI18n()
const { unitLabel } = useUnitFormat()
</script>

<template>
  <HealthDayListItem
    :day="day"
    :label-of="labelOf"
    :edit-label="t('health.water.actions.edit')"
    :delete-label="t('health.water.actions.delete')"
    @edit="(entry) => emit('edit', entry)"
    @delete="(entry) => emit('delete', entry)"
  >
    <template #value="{ record }">
      {{ record.amountMl === null ? '—' : formatWater(record.amountMl, units, unitLabel) }}
    </template>
  </HealthDayListItem>
</template>
