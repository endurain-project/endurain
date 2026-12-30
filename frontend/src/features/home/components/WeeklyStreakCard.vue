<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Trophy } from '@lucide/vue'

import type { StreakTargetUnit, StreakWeek, WeeklyStreak } from '@/features/streaks/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { cn } from '@/lib/utils'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'
import StreakRing from '@/features/home/components/StreakRing.vue'
import StreakWeekDays from '@/features/home/components/StreakWeekDays.vue'
import { useStreakStatus } from '@/features/home/composables/useStreakStatus'

const props = defineProps<{
  /** The streak to show; `undefined` until it is read, and `null` when the user keeps none. */
  streak: WeeklyStreak | null | undefined
  /** Whether the streak could not be read. */
  isError?: boolean
  /** Whether the streak is another user's, who is not told what the week still needs. */
  isOtherUser?: boolean
}>()

const emit = defineEmits<{
  /** Emitted when the user asks to read the streak again. */
  retry: []
}>()

const { t } = useI18n()
const { formatDate } = useDateTimeFormat()
const { weekText, atRiskText } = useStreakStatus(() => props.streak)

const warning = computed(() => (props.isOtherUser ? null : atRiskText.value))

/** Whether the running streak is the longest one so far. */
const isPersonalBest = computed(
  () =>
    !!props.streak &&
    props.streak.currentStreakWeeks > 0 &&
    props.streak.currentStreakWeeks >= props.streak.longestStreakWeeks,
)

/** The longest streak with the weeks it began and ended. */
const longestText = computed(() => {
  if (!props.streak || props.streak.longestStreakWeeks === 0) {
    return t('home.streak.longest.none')
  }
  const { longestStreakWeeks: count, longestStreakStartDate, longestStreakEndDate } = props.streak
  return t('home.streak.longest.range', {
    weeks: t('home.streak.weeks', { count }, count),
    start: formatDate(longestStreakStartDate, 'UTC'),
    end: formatDate(longestStreakEndDate, 'UTC'),
  })
})

/** Describes one week of the history of a streak that counts the given unit. */
function weekLabel(week: StreakWeek, unit: StreakTargetUnit): string {
  return t(
    `home.streak.${unit}.${week.isMet ? 'weekMet' : 'weekMissed'}`,
    { date: formatDate(week.startDate, 'UTC'), count: week.count },
    week.count,
  )
}

/** The fill of one week of the history. */
function weekClass(week: StreakWeek): string {
  if (week.isMet) {
    return 'bg-goal'
  }
  return week.count > 0 ? 'bg-brand/40' : 'bg-muted-foreground/15'
}
</script>

<template>
  <!-- Shown only once there is a streak, so a user who keeps none never sees a placeholder disappear. -->
  <Card
    v-if="streak || (streak === undefined && isError)"
    class="@container flex flex-col gap-3"
    data-testid="weekly-streak"
  >
    <h2 class="text-card-heading">{{ t('home.streak.title') }}</h2>

    <template v-if="streak">
      <div class="flex flex-col gap-4 @lg:flex-row @lg:items-center @lg:gap-10">
        <!-- Current streak -->
        <div class="flex shrink-0 items-center gap-3">
          <StreakRing :streak="streak" class="size-14" />
          <div class="min-w-0">
            <p class="text-metric font-medium" data-testid="streak-current">
              {{
                t(
                  'home.streak.weeks',
                  { count: streak.currentStreakWeeks },
                  streak.currentStreakWeeks,
                )
              }}
            </p>
            <p v-if="isPersonalBest" class="flex items-center gap-1 text-hint text-goal">
              <Trophy class="size-3.5" aria-hidden="true" />
              {{ t('home.streak.personalBest') }}
            </p>
            <p v-else class="text-hint">{{ t('home.streak.current') }}</p>
          </div>
        </div>

        <!-- This week -->
        <div class="flex min-w-0 flex-1 flex-col gap-3">
          <StreakWeekDays :streak="streak" />
          <div class="flex flex-col gap-1">
            <p
              :class="cn('text-hint', streak.isCurrentWeekMet && 'text-goal')"
              data-testid="streak-week"
            >
              {{ weekText }}
            </p>
            <p v-if="warning" class="text-hint text-warning" data-testid="streak-at-risk">
              {{ warning }}
            </p>
          </div>
        </div>
      </div>

      <!-- The latest weeks, oldest first -->
      <div class="flex flex-col gap-1.5">
        <ol class="flex gap-1" :aria-label="t('home.streak.history.label')">
          <li
            v-for="(week, index) in streak.recentWeeks"
            :key="week.startDate"
            :class="
              cn(
                'h-3 flex-1 rounded-sm',
                weekClass(week),
                index === streak.recentWeeks.length - 1 &&
                  'ring-1 ring-foreground/40 ring-offset-1 ring-offset-card',
              )
            "
            :title="weekLabel(week, streak.targetUnit)"
          >
            <span class="sr-only">{{ weekLabel(week, streak.targetUnit) }}</span>
          </li>
        </ol>
        <div class="flex justify-between text-micro text-muted-foreground" aria-hidden="true">
          <span>
            {{ t('home.streak.history.weeksAgo', { count: streak.recentWeeks.length - 1 }) }}
          </span>
          <span>{{ t('home.stats.thisWeek') }}</span>
        </div>
      </div>

      <p class="border-t border-border pt-3 text-hint">{{ longestText }}</p>
    </template>

    <ErrorState v-else class="py-4" :title="t('home.streak.loadError')" @retry="emit('retry')">
      <template #action="{ retry }">
        <Button variant="outline" @click="retry">{{ t('home.feed.error.retry') }}</Button>
      </template>
    </ErrorState>
  </Card>
</template>
