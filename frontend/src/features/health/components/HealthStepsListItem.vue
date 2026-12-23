<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown } from '@lucide/vue'

import type { HealthDay, StepsEntry } from '@/features/health/types'

import HealthRecordActions from '@/features/health/components/HealthRecordActions.vue'
import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import { Button } from '@/components/ui/button'
import { formatHealthEntryDate, formatSteps } from '@/features/health/utils/healthFormat'

const props = defineProps<{
  /** The day to render: its first record is the one used for the day. */
  day: HealthDay<StepsEntry>
  /** Names the data source with an id. */
  labelOf: (dataSourceId: string) => string
}>()
const emit = defineEmits<{ edit: [entry: StepsEntry]; delete: [entry: StepsEntry] }>()

const { t, locale } = useI18n()

/** Whether the record of every source is on screen, on a day that has several. */
const expanded = ref(false)

const usedRecord = computed(() => props.day.records[0])
const hasSeveralSources = computed(() => props.day.records.length > 1)
const dateLabel = computed(() => formatHealthEntryDate(props.day.date, locale.value))

/** A record's step count, or an em dash when it carries none. */
function stepsLabel(record: StepsEntry): string {
  return record.steps === null ? '—' : formatSteps(record.steps)
}
</script>

<template>
  <div v-if="usedRecord" class="px-4 py-3">
    <div class="flex items-center justify-between gap-3">
      <div class="flex min-w-0 items-center gap-2">
        <p class="text-item-title">{{ stepsLabel(usedRecord) }}</p>
        <HealthSourceLabel
          v-if="usedRecord.source !== 'manual'"
          class="text-hint"
          :kind="usedRecord.source"
          :label="labelOf(usedRecord.dataSourceId)"
        />
      </div>
      <Button
        v-if="hasSeveralSources"
        variant="ghost"
        size="sm"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
      >
        {{ t('health.steps.sourceCount', { count: day.records.length }) }}
        <ChevronDown
          class="size-4 transition-transform"
          :class="{ 'rotate-180': expanded }"
          aria-hidden="true"
        />
      </Button>
      <HealthRecordActions
        v-else
        :editable="usedRecord.source === 'manual'"
        :edit-label="t('health.steps.actions.edit')"
        :delete-label="t('health.steps.actions.delete')"
        @edit="emit('edit', usedRecord)"
        @delete="emit('delete', usedRecord)"
      />
    </div>
    <p class="text-hint">{{ dateLabel }}</p>
    <ul v-if="hasSeveralSources && expanded" class="mt-2 divide-y divide-border">
      <li
        v-for="record in day.records"
        :key="record.id"
        class="flex items-center justify-between gap-3 py-1"
      >
        <div class="flex min-w-0 items-center gap-2 text-body">
          <span>{{ stepsLabel(record) }}</span>
          <HealthSourceLabel
            class="text-hint"
            :kind="record.source"
            :label="labelOf(record.dataSourceId)"
          />
        </div>
        <HealthRecordActions
          :editable="record.source === 'manual'"
          :edit-label="t('health.steps.actions.edit')"
          :delete-label="t('health.steps.actions.delete')"
          @edit="emit('edit', record)"
          @delete="emit('delete', record)"
        />
      </li>
    </ul>
  </div>
</template>
