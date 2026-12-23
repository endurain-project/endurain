<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { Schemas } from '@/types'
import type { HealthDay, WeightEntry } from '@/features/health/types'

import HealthDayListItem from '@/features/health/components/HealthDayListItem.vue'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatBmi, formatBodyMass, formatWeight } from '@/features/health/utils/healthFormat'

defineProps<{
  /** The day to render: its first record is the one used for the day. */
  day: HealthDay<WeightEntry>
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
  /** The measurement system used to present body mass (kg or lb). */
  weightUnits: Schemas['Units']
}>()
const emit = defineEmits<{ edit: [entry: WeightEntry]; delete: [entry: WeightEntry] }>()

const { t } = useI18n()
const { unitLabel, percent } = useUnitFormat()

/** The details button's label, or `null` for a record with no body-composition metric. */
function detailsLabelOf(record: WeightEntry): string | null {
  const details = [
    record.bmi,
    record.bodyFatPct,
    record.bodyWaterPct,
    record.boneMassKg,
    record.muscleMassKg,
  ]
  return details.some((value) => value !== null) ? t('health.weight.toggleDetails') : null
}
</script>

<template>
  <HealthDayListItem
    :day="day"
    :label-of="labelOf"
    :edit-label="t('health.weight.actions.edit')"
    :delete-label="t('health.weight.actions.delete')"
    :details-label-of="detailsLabelOf"
    @edit="(entry) => emit('edit', entry)"
    @delete="(entry) => emit('delete', entry)"
  >
    <template #value="{ record }">
      {{ record.weightKg === null ? '—' : formatWeight(record.weightKg, weightUnits, unitLabel) }}
    </template>
    <template #details="{ record }">
      <dl class="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 sm:grid-cols-3">
        <div v-if="record.bmi !== null">
          <dt class="text-caption">{{ t('health.weight.detail.bmi') }}</dt>
          <dd class="text-hint">{{ formatBmi(record.bmi) }}</dd>
        </div>
        <div v-if="record.bodyFatPct !== null">
          <dt class="text-caption">{{ t('health.weight.detail.bodyFat') }}</dt>
          <dd class="text-hint">{{ percent(record.bodyFatPct, 1) }}</dd>
        </div>
        <div v-if="record.bodyWaterPct !== null">
          <dt class="text-caption">{{ t('health.weight.detail.bodyWater') }}</dt>
          <dd class="text-hint">{{ percent(record.bodyWaterPct, 1) }}</dd>
        </div>
        <div v-if="record.boneMassKg !== null">
          <dt class="text-caption">{{ t('health.weight.detail.boneMass') }}</dt>
          <dd class="text-hint">{{ formatBodyMass(record.boneMassKg, weightUnits, unitLabel) }}</dd>
        </div>
        <div v-if="record.muscleMassKg !== null">
          <dt class="text-caption">{{ t('health.weight.detail.muscleMass') }}</dt>
          <dd class="text-hint">
            {{ formatBodyMass(record.muscleMassKg, weightUnits, unitLabel) }}
          </dd>
        </div>
      </dl>
    </template>
  </HealthDayListItem>
</template>
