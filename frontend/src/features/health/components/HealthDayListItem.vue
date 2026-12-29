<script setup lang="ts" generic="Entry extends HealthSourcedEntry">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronDown } from '@lucide/vue'

import type { HealthDay, HealthSourcedEntry } from '@/features/health/types'

import HealthRecordRow from '@/features/health/components/HealthRecordRow.vue'
import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import { Button } from '@/components/ui/button'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

/**
 * A day of a metric that can have one record per data source. It shows the record used for the
 * day; a day with several expands to one row per source, each with its own actions.
 */
const props = withDefaults(
  defineProps<{
    /** The day to render: its first record is the one used for the day. */
    day: HealthDay<Entry>
    /** Names the data source with an id. */
    labelOf: (dataSourceId: string) => string
    /** Accessible label of the edit buttons. */
    editLabel: string
    /** Accessible label of the delete buttons. */
    deleteLabel: string
    /** Accessible label of the button that reveals a record's details, or `null` when it has none. */
    detailsLabelOf?: (record: Entry) => string | null
  }>(),
  { detailsLabelOf: () => null },
)
const emit = defineEmits<{ edit: [entry: Entry]; delete: [entry: Entry] }>()
defineSlots<{
  /** A record's value. */
  value: (scope: { record: Entry }) => unknown
  /** A record's details. */
  details?: (scope: { record: Entry }) => unknown
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()

/** Whether the record of every source is on screen, on a day that has several. */
const expanded = ref(false)

const usedRecord = computed(() => props.day.records[0])
const hasSeveralSources = computed(() => props.day.records.length > 1)
const dateLabel = computed(() => formatDate(props.day.date, 'UTC'))

/** The name of the source the day's value comes from, or `null` when the user entered it. */
const usedSourceLabel = computed(() =>
  usedRecord.value && usedRecord.value.source !== 'manual'
    ? props.labelOf(usedRecord.value.dataSourceId)
    : null,
)
</script>

<template>
  <div v-if="usedRecord" class="px-4 py-3">
    <template v-if="hasSeveralSources">
      <div class="flex items-center justify-between gap-3">
        <div class="flex min-w-0 items-center gap-2">
          <p class="text-item-title"><slot name="value" :record="usedRecord" /></p>
          <HealthSourceLabel
            v-if="usedSourceLabel !== null"
            class="text-hint"
            :provider="usedRecord.source"
            :label="usedSourceLabel"
          />
        </div>
        <Button variant="ghost" size="sm" :aria-expanded="expanded" @click="expanded = !expanded">
          {{ t('health.sources.count', { count: day.records.length }) }}
          <ChevronDown
            class="size-4 transition-transform"
            :class="{ 'rotate-180': expanded }"
            aria-hidden="true"
          />
        </Button>
      </div>
      <p class="text-hint">{{ dateLabel }}</p>
      <ul v-if="expanded" class="mt-2 divide-y divide-border">
        <li v-for="record in day.records" :key="record.id" class="py-1">
          <HealthRecordRow
            :record="record"
            :source-label="labelOf(record.dataSourceId)"
            :edit-label="editLabel"
            :delete-label="deleteLabel"
            :details-label="detailsLabelOf(record)"
            @edit="emit('edit', record)"
            @delete="emit('delete', record)"
          >
            <p class="text-body"><slot name="value" :record="record" /></p>
            <template #details><slot name="details" :record="record" /></template>
          </HealthRecordRow>
        </li>
      </ul>
    </template>
    <HealthRecordRow
      v-else
      :record="usedRecord"
      :source-label="usedSourceLabel"
      :edit-label="editLabel"
      :delete-label="deleteLabel"
      :details-label="detailsLabelOf(usedRecord)"
      @edit="emit('edit', usedRecord)"
      @delete="emit('delete', usedRecord)"
    >
      <p class="text-item-title"><slot name="value" :record="usedRecord" /></p>
      <template #hint>
        <p class="text-hint">{{ dateLabel }}</p>
      </template>
      <template #details><slot name="details" :record="usedRecord" /></template>
    </HealthRecordRow>
  </div>
</template>
