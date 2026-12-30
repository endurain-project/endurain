<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Target } from '@lucide/vue'

import type { CompletedGoal } from '@/features/activities/types'

import {
  ACTIVITY_TYPE_LABEL_KEYS,
  GOAL_METRIC_LABEL_KEYS,
  INTERVAL_LABEL_KEYS,
} from '@/features/goals/utils/goalFormat'

const props = defineProps<{
  /** The goals the activity completed, the one to show first; none shows nothing. */
  goals: CompletedGoal[]
}>()

const { t } = useI18n()

const headline = computed(() => props.goals[0])
const others = computed(() => props.goals.length - 1)
</script>

<template>
  <div
    v-if="headline"
    class="flex items-center gap-3 rounded-input border border-goal/40 bg-goal/10 px-3 py-2"
    data-testid="activity-goal-banner"
  >
    <Target class="size-6 shrink-0 text-goal" aria-hidden="true" />
    <span class="flex min-w-0 flex-1 flex-col">
      <span class="text-hint">{{ t('activities.completedGoals.title') }}</span>
      <span class="text-item-title">
        {{ t(ACTIVITY_TYPE_LABEL_KEYS[headline.activityType]) }} ·
        {{ t(INTERVAL_LABEL_KEYS[headline.interval]) }} ·
        {{ t(GOAL_METRIC_LABEL_KEYS[headline.metric]) }}
      </span>
      <span v-if="others > 0" class="text-hint">
        {{ t('activities.completedGoals.more', { count: others }, others) }}
      </span>
    </span>
  </div>
</template>
