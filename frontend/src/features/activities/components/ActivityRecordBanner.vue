<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { RouterLink } from 'vue-router'
import { ChevronRight, Medal, Trophy } from '@lucide/vue'

import type { ActivityRecord } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'

import RecordEffortValue from '@/features/activities/components/RecordEffortValue.vue'
import {
  BEST_EFFORTS_ANCHOR,
  rankLabelKey,
  recordLabelKey,
} from '@/features/activities/utils/records'
import { cn } from '@/lib/utils'

const props = defineProps<{
  /** The places the activity took, the one to show first; none shows nothing. */
  records: ActivityRecord[]
  units: Units
}>()

const { t } = useI18n()

const headline = computed(() => props.records[0])
const isBest = computed(() => headline.value?.rankWhenSet === 1)
const others = computed(() => props.records.length - 1)
/** The best efforts of the activity that holds the record: for a multisport activity, one of its legs. */
const route = computed(() => ({
  name: 'activity',
  params: { id: headline.value?.activityId },
  hash: `#${BEST_EFFORTS_ANCHOR}`,
}))
</script>

<template>
  <RouterLink
    v-if="headline"
    :to="route"
    :class="
      cn(
        'flex items-center gap-3 rounded-input border px-3 py-2 transition-colors',
        isBest
          ? 'border-goal/40 bg-goal/10 hover:bg-goal/20'
          : 'border-border bg-muted hover:bg-accent',
      )
    "
    data-testid="activity-record-banner"
  >
    <component
      :is="isBest ? Trophy : Medal"
      :class="cn('size-6 shrink-0', isBest ? 'text-goal' : 'text-muted-foreground')"
      aria-hidden="true"
    />
    <span class="flex min-w-0 flex-1 flex-col">
      <span class="text-hint">{{ t(rankLabelKey(headline.rankWhenSet)) }}</span>
      <span class="flex flex-wrap items-baseline gap-x-2 text-item-title">
        <span>{{ t(recordLabelKey(headline.recordType)) }}</span>
        <RecordEffortValue :effort="headline" :units="units" />
      </span>
      <span v-if="others > 0" class="text-hint">
        {{ t('activities.bestEfforts.more', { count: others }, others) }}
      </span>
    </span>
    <ChevronRight class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
  </RouterLink>
</template>
