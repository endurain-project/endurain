<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { HealthDay, StepsEntry } from '@/features/health/types'

import HealthDayListItem from '@/features/health/components/HealthDayListItem.vue'
import { formatSteps } from '@/features/health/utils/healthFormat'

defineProps<{
  /** The day to render: its first record is the one used for the day. */
  day: HealthDay<StepsEntry>
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
}>()
const emit = defineEmits<{ edit: [entry: StepsEntry]; delete: [entry: StepsEntry] }>()

const { t } = useI18n()
</script>

<template>
  <HealthDayListItem
    :day="day"
    :label-of="labelOf"
    :edit-label="t('health.steps.actions.edit')"
    :delete-label="t('health.steps.actions.delete')"
    @edit="(entry) => emit('edit', entry)"
    @delete="(entry) => emit('delete', entry)"
  >
    <template #value="{ record }">
      {{ record.steps === null ? '—' : formatSteps(record.steps) }}
    </template>
  </HealthDayListItem>
</template>
