<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'

import type { ActivitySummary } from '@/features/activities/types'

import { ActivityTypeBadge } from '@/components/ui/activity-type-badge'
import { presentActivityType } from '@/features/activities/utils/activityType'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'

/**
 * One activity row in the search results: type icon, name, start date, and a
 * coloured type badge, linking to the activity detail view.
 */
const props = defineProps<{ activity: ActivitySummary }>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()

const presentation = computed(() => presentActivityType(props.activity.activityType))

/** The localized start date, or `null` when the activity has no/invalid time. */
const dateLabel = computed(
  () => formatDate(props.activity.startTime, props.activity.timezone) || null,
)
</script>

<template>
  <RouterLink
    :to="{ name: 'activity', params: { id: activity.id } }"
    class="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-muted/50"
  >
    <span
      class="flex size-10 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground"
    >
      <component :is="presentation.icon" class="size-5" aria-hidden="true" />
    </span>
    <div class="min-w-0 flex-1">
      <p class="truncate font-medium text-foreground">{{ activity.name }}</p>
      <p v-if="dateLabel" class="truncate text-hint">{{ dateLabel }}</p>
    </div>
    <ActivityTypeBadge :type="presentation.badge" :icon="presentation.icon" class="shrink-0">
      {{ t(presentation.labelKey) }}
    </ActivityTypeBadge>
  </RouterLink>
</template>
