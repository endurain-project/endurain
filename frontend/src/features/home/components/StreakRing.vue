<script setup lang="ts">
import { computed, type HTMLAttributes } from 'vue'
import { useI18n } from 'vue-i18n'
import { Flame } from '@lucide/vue'

import type { WeeklyStreak } from '@/features/streaks/types'

import { cn } from '@/lib/utils'
import { useStreakStatus } from '@/features/home/composables/useStreakStatus'

/**
 * A flame in a ring that fills as the current week gets closer to the target. The flame's colour is
 * the state of the streak, so it stays grey without one while the ring already fills.
 */
const props = defineProps<{
  /** The streak to show. */
  streak: WeeklyStreak
  /** The size of the ring, e.g. `size-14`. */
  class?: HTMLAttributes['class']
}>()

const { t } = useI18n()
const { toneClass, weekText } = useStreakStatus(() => props.streak)

/** What the current week counts towards the target, at most all of it. */
const done = computed(() => Math.min(props.streak.currentWeekCount, props.streak.minPerWeek))

/** The filled part of the ring, in percent. */
const percentage = computed(() => (done.value / props.streak.minPerWeek) * 100)
</script>

<template>
  <div
    :class="cn('relative flex shrink-0 items-center justify-center', props.class)"
    role="progressbar"
    :aria-valuenow="done"
    aria-valuemin="0"
    :aria-valuemax="streak.minPerWeek"
    :aria-valuetext="weekText"
    :aria-label="t('home.stats.thisWeek')"
  >
    <svg
      viewBox="0 0 52 52"
      class="absolute inset-0 size-full -rotate-90"
      fill="none"
      stroke-width="4"
      aria-hidden="true"
    >
      <circle cx="26" cy="26" r="24" class="stroke-muted-foreground/20" />
      <circle
        v-if="percentage > 0"
        cx="26"
        cy="26"
        r="24"
        pathLength="100"
        :stroke-dasharray="`${percentage} 100`"
        stroke-linecap="round"
        stroke="currentColor"
        :class="streak.currentStreakWeeks > 0 ? toneClass : 'text-primary'"
        data-testid="streak-ring-progress"
      />
    </svg>
    <Flame :class="cn('size-6', toneClass)" aria-hidden="true" />
  </div>
</template>
