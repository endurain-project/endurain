<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { ArrowDown, ArrowUp } from '@lucide/vue'

import type { ActivitySortBy, ActivitySortOrder } from '@/features/activities/services/activities'

import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/select'
import {
  ACTIVITY_SORT_OPTIONS,
  type ActivitySortOption,
} from '@/features/activities/utils/activitySortOptions'

/** The header of a list of activities: how many there are, and what they are sorted by. */
withDefaults(
  defineProps<{
    /** How many activities the list has, across all its pages. */
    total: number
    /** What the list can be sorted by. */
    options?: readonly ActivitySortOption[]
  }>(),
  { options: () => ACTIVITY_SORT_OPTIONS },
)
const sortBy = defineModel<ActivitySortBy>('sortBy', { required: true })
const sortOrder = defineModel<ActivitySortOrder>('sortOrder', { required: true })

const { t } = useI18n()

/** Flips the sort direction between ascending and descending. */
function toggleSortOrder(): void {
  sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
}
</script>

<template>
  <div class="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
    <p class="text-hint">{{ t('activities.list.resultCount', { count: total }) }}</p>
    <div class="flex items-center gap-2">
      <Select v-model="sortBy" class="w-auto" :aria-label="t('activities.list.sort.label')">
        <option v-for="option in options" :key="option.value" :value="option.value">
          {{ t(option.labelKey) }}
        </option>
      </Select>
      <Button
        variant="outline"
        size="icon"
        :aria-label="
          sortOrder === 'desc'
            ? t('activities.list.sort.descending')
            : t('activities.list.sort.ascending')
        "
        @click="toggleSortOrder"
      >
        <ArrowDown v-if="sortOrder === 'desc'" class="size-4" aria-hidden="true" />
        <ArrowUp v-else class="size-4" aria-hidden="true" />
      </Button>
    </div>
  </div>
</template>
