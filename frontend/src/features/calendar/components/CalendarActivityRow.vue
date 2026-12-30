<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { Lock } from '@lucide/vue'

import type { ActivitySummary } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { ActivityTrainingLoad } from '@/features/training/types'

import { activityBadgeClasses } from '@/components/ui/activity-type-badge'
import { useUnitFormat } from '@/composables/useUnitFormat'
import {
  activityTypeIsDistanceBased,
  presentActivityType,
} from '@/features/activities/utils/activityType'
import { formatDistance } from '@/features/activities/utils/format'
import { cn } from '@/lib/utils'
import { formatNumber } from '@/utils/formatNumber'
import { secondsToHoursMinutes } from '@/utils/datetime'

/** One activity of the selected day, with its distance, time and training load. */
const props = defineProps<{
  activity: ActivitySummary
  /** Its training load; absent until it is read. */
  load?: ActivityTrainingLoad
  units: Units
}>()

const { t } = useI18n()
const { duration, formatMetric } = useUnitFormat()

const sport = computed(() => presentActivityType(props.activity.activityType))
const details = computed(() => {
  const { activityType, distance, totalTimerTime } = props.activity
  const { hours, minutes } = secondsToHoursMinutes(totalTimerTime ?? 0)
  return [
    activityTypeIsDistanceBased(activityType) && distance
      ? formatMetric(formatDistance(distance, activityType, props.units))
      : null,
    duration(hours, minutes),
  ]
    .filter((part) => part !== null)
    .join(' · ')
})
</script>

<template>
  <li class="flex items-center gap-3">
    <span
      :class="
        cn(
          'flex size-8 shrink-0 items-center justify-center rounded-full',
          activityBadgeClasses[sport.badge],
        )
      "
    >
      <component :is="sport.icon" class="size-4" aria-hidden="true" />
    </span>
    <div class="min-w-0 flex-1">
      <RouterLink
        :to="{ name: 'activity', params: { id: activity.id } }"
        class="block truncate rounded text-item-title outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
      >
        {{ activity.name || t(sport.labelKey) }}
      </RouterLink>
      <p class="text-hint">{{ details }}</p>
    </div>
    <p v-if="load?.detailLocked" class="shrink-0">
      <Lock class="size-4 text-muted-foreground" aria-hidden="true" />
      <span class="sr-only">{{ t('training.load.load') }}: {{ t('calendar.locked') }}</span>
    </p>
    <p v-else-if="load && load.load !== null" class="shrink-0 text-end">
      <span class="block text-item-title">{{ formatNumber(load.load) }}</span>
      <span class="block text-hint">{{ t('training.load.load') }}</span>
    </p>
  </li>
</template>
