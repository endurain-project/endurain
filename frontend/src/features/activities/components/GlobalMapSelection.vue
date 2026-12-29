<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { X } from '@lucide/vue'

import type { ActivityTrack, Outing } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import { Button } from '@/components/ui/button'
import { useUnitFormat } from '@/composables/useUnitFormat'
import {
  activityTypeIsDistanceBased,
  presentActivityType,
} from '@/features/activities/utils/activityType'
import { formatDistance, formatHmsDuration } from '@/features/activities/utils/format'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'
import { formatTotalDistance } from '@/utils/units'

/**
 * A list of outings on the global map, such as the ones under the last click, each activity shown from its track. A
 * busy spot can hold hundreds, so they are listed a page at a time.
 */
const props = defineProps<{
  /** The outings, in the order to list them. */
  outings: Outing[]
  /** Whether the outings are a selection, headed by their number and a button to clear it. */
  selection: boolean
  /** The viewer's unit system. */
  units: Units
}>()

const emit = defineEmits<{
  /** The viewer cleared the selection. */
  clear: []
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { formatMetric } = useUnitFormat()

/** The outings listed at first, and added by each "Show more". */
const PAGE_SIZE = 10

const listed = ref(PAGE_SIZE)
// Other outings start over at the first page; the same ones listed again, as a filter rebuilds them, keep it.
watch(
  () => props.outings.map((outing) => outing.id).join(),
  () => {
    listed.value = PAGE_SIZE
  },
)
const shown = computed(() => props.outings.slice(0, listed.value))

/** The journey's headline: its number of activities, its dates and its total distance. */
function journeySummary(outing: Outing): string {
  const journey = outing.journey
  if (!journey) {
    return ''
  }
  const total = outing.activities.reduce((sum, activity) => sum + activity.distance, 0)
  return [
    t('activities.globalMap.panel.journeyActivities', { count: journey.activityIds.length }),
    t('activities.globalMap.panel.journeyDates', {
      start: formatDate(journey.startDate, 'UTC'),
      end: formatDate(journey.endDate, 'UTC'),
    }),
    formatMetric(formatTotalDistance(total, props.units)),
  ].join(' · ')
}

/** An activity's local start date, distance (for a distance sport) and moving time, on one line. */
function detailsOf(activity: ActivityTrack): string {
  const parts = [formatDate(activity.startDate, 'UTC')]
  if (activityTypeIsDistanceBased(activity.activityType)) {
    parts.push(formatMetric(formatDistance(activity.distance, activity.activityType, props.units)))
  }
  const duration = formatHmsDuration(activity.totalTimerTime)
  if (duration !== '--') {
    parts.push(duration)
  }
  return parts.join(' · ')
}
</script>

<template>
  <section
    class="flex flex-col"
    :aria-label="
      selection
        ? t('activities.globalMap.panel.selection')
        : t('activities.globalMap.panel.journeys')
    "
  >
    <header
      v-if="selection"
      class="flex items-center justify-between gap-2 border-b border-border py-1 pr-2 pl-4"
    >
      <h2 class="text-item-title tabular-nums">
        {{ t('activities.globalMap.panel.selected', { count: outings.length }) }}
      </h2>
      <Button
        variant="ghost"
        size="icon"
        :aria-label="t('activities.globalMap.panel.clear')"
        @click="emit('clear')"
      >
        <X class="size-4" />
      </Button>
    </header>
    <div class="min-h-0 flex-1 divide-y divide-border overflow-y-auto">
      <section v-for="outing in shown" :key="outing.id" class="py-1">
        <div v-if="outing.journey" class="px-4 pt-2 pb-1">
          <p class="text-item-title">{{ t('activities.globalMap.panel.journey') }}</p>
          <p class="text-hint tabular-nums">{{ journeySummary(outing) }}</p>
        </div>
        <RouterLink
          v-for="activity in outing.activities"
          :key="activity.activityId"
          :to="{ name: 'activity', params: { id: activity.activityId } }"
          class="flex items-center gap-3 px-4 py-2 transition-colors outline-none hover:bg-muted/50 focus-visible:bg-muted/50"
        >
          <span
            class="flex size-9 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground"
          >
            <component
              :is="presentActivityType(activity.activityType).icon"
              class="size-5"
              aria-hidden="true"
            />
          </span>
          <span class="min-w-0 flex-1">
            <span class="block truncate font-medium text-foreground">{{ activity.name }}</span>
            <span class="block truncate text-hint tabular-nums">{{ detailsOf(activity) }}</span>
          </span>
        </RouterLink>
      </section>
      <div v-if="outings.length > shown.length" class="p-3">
        <Button variant="outline" class="w-full" @click="listed += PAGE_SIZE">
          {{ t('activities.globalMap.panel.showMore') }}
        </Button>
      </div>
    </div>
  </section>
</template>
