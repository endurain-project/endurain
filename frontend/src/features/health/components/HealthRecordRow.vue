<script setup lang="ts">
import { ref } from 'vue'
import { ChevronDown, Pencil, Trash2 } from '@lucide/vue'

import type { HealthSourcedEntry } from '@/features/health/types'

import HealthSourceLabel from '@/features/health/components/HealthSourceLabel.vue'
import { Button } from '@/components/ui/button'

/**
 * One data source's record of a day: its value, its source, its actions and, on demand, its
 * details. Only a record the user entered in Endurain can be edited; any record can be deleted.
 */
defineProps<{
  /** The record to render. */
  record: HealthSourcedEntry
  /** The name of the record's data source, or `null` to leave it out. */
  sourceLabel: string | null
  /** Accessible label of the edit button. */
  editLabel: string
  /** Accessible label of the delete button. */
  deleteLabel: string
  /** Accessible label of the button that reveals the details, or `null` without any. */
  detailsLabel: string | null
}>()
const emit = defineEmits<{ edit: []; delete: [] }>()
defineSlots<{
  /** The record's value. */
  default: () => unknown
  /** A line under the value. */
  hint?: () => unknown
  /** What the details button reveals. */
  details?: () => unknown
}>()

const expanded = ref(false)
</script>

<template>
  <div>
    <div class="flex items-center justify-between gap-3">
      <div class="flex min-w-0 items-center gap-2">
        <slot />
        <HealthSourceLabel
          v-if="sourceLabel !== null"
          class="text-hint"
          :provider="record.source"
          :label="sourceLabel"
        />
      </div>
      <div class="flex shrink-0 items-center gap-1">
        <Button
          v-if="detailsLabel !== null"
          variant="ghost"
          size="icon-sm"
          :aria-label="detailsLabel"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >
          <ChevronDown
            class="size-4 transition-transform"
            :class="{ 'rotate-180': expanded }"
            aria-hidden="true"
          />
        </Button>
        <Button
          v-if="record.source === 'manual'"
          variant="ghost"
          size="icon-sm"
          :aria-label="editLabel"
          @click="emit('edit')"
        >
          <Pencil class="size-4" aria-hidden="true" />
        </Button>
        <Button
          variant="ghostDestructive"
          size="icon-sm"
          :aria-label="deleteLabel"
          @click="emit('delete')"
        >
          <Trash2 class="size-4" aria-hidden="true" />
        </Button>
      </div>
    </div>
    <slot name="hint" />
    <slot v-if="detailsLabel !== null && expanded" name="details" />
  </div>
</template>
