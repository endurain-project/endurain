<script setup lang="ts">
import { useI18n } from 'vue-i18n'

import type { HealthDay, SleepListEntry } from '@/features/health/types'

import HealthDayListItem from '@/features/health/components/HealthDayListItem.vue'
import HealthSleepDetails from '@/features/health/components/HealthSleepDetails.vue'
import { useUnitFormat } from '@/composables/useUnitFormat'
import { formatHoursMinutes } from '@/features/health/utils/healthFormat'

defineProps<{
  /** The day to render: its first record is the one used for the day. */
  day: HealthDay<SleepListEntry>
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
}>()
const emit = defineEmits<{ edit: [entry: SleepListEntry]; delete: [entry: SleepListEntry] }>()

const { t } = useI18n()
const { duration } = useUnitFormat()

/** The details button's label, or `null` for a night with nothing but its duration. */
function detailsLabelOf(record: SleepListEntry): string | null {
  const details = [
    record.sleepScoreOverall,
    record.sleepScoreQuality,
    record.sleepScoreDuration,
    record.hrvStatus,
    record.overnightHrv,
    record.overnightHrvSdnn,
    record.deepSleepSeconds,
    record.deepPercentageScore,
    record.lightSleepSeconds,
    record.lightPercentageScore,
    record.remSleepSeconds,
    record.remPercentageScore,
    record.awakeSleepSeconds,
    record.awakeCountScore,
    record.restingHeartRate,
    record.avgSkinTempDeviation,
    record.avgSkinTemp,
    record.avgSleepStress,
    record.awakeCount,
    record.avgHeartRate,
    record.minHeartRate,
    record.maxHeartRate,
    record.avgSpo2,
    record.lowestSpo2,
    record.highestSpo2,
    record.avgRespiration,
    record.lowestRespiration,
    record.highestRespiration,
  ]
  return record.hasSleepStages || details.some((value) => value !== null)
    ? t('health.sleep.toggleDetails')
    : null
}
</script>

<template>
  <HealthDayListItem
    :day="day"
    :label-of="labelOf"
    :edit-label="t('health.sleep.actions.edit')"
    :delete-label="t('health.sleep.actions.delete')"
    :details-label-of="detailsLabelOf"
    @edit="(entry) => emit('edit', entry)"
    @delete="(entry) => emit('delete', entry)"
  >
    <template #value="{ record }">
      {{
        record.totalSleepSeconds === null
          ? '—'
          : formatHoursMinutes(record.totalSleepSeconds, duration)
      }}
      <span v-if="record.sleepScoreOverall !== null" class="ms-2 text-caption">
        {{ t('health.sleep.score') }} {{ record.sleepScoreOverall }}
      </span>
    </template>
    <template #details="{ record }">
      <HealthSleepDetails :entry="record" :source-label="labelOf(record.dataSourceId)" />
    </template>
  </HealthDayListItem>
</template>
