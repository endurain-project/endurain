<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Flame, Trophy } from '@lucide/vue'

import type { StreakTargetUnit, StreakWeek, WeeklyStreak } from '@/features/streaks/types'

import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ErrorState } from '@/components/ui/error-state'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { useDateTimeFormat } from '@/features/auth/composables/useDateTimeFormat'
import { useStreakStatus } from '@/features/streaks/composables/useStreakStatus'

const props = defineProps<{
  /** The streak to show; `null` or `undefined` until it is read. */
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
const { flameClass, weekText, atRiskText } = useStreakStatus(() => props.streak)

const warning = computed(() => (props.isOtherUser ? null : atRiskText.value))

/** The current week's progress towards the target, as a CSS width. */
const progressWidth = computed(() => {
  if (!props.streak) {
    return '0%'
  }
  const { currentWeekCount, minPerWeek } = props.streak
  return `${Math.min(100, Math.round((currentWeekCount / minPerWeek) * 100))}%`
})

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
  <Card class="@container flex flex-col gap-3" data-testid="weekly-streak">
    <h2 class="text-card-heading">{{ t('home.streak.title') }}</h2>

    <template v-if="streak">
      <div class="flex flex-col gap-3 @lg:flex-row @lg:items-center @lg:gap-6">
        <!-- Current streak -->
        <div class="flex items-center gap-3">
          <div
            :class="
              cn('flex size-12 shrink-0 items-center justify-center rounded-full', flameClass)
            "
          >
            <Flame class="size-6" aria-hidden="true" />
          </div>
          <div class="min-w-0">
            <p class="text-metric" data-testid="streak-current">
              {{
                t(
                  'home.streak.weeks',
                  { count: streak.currentStreakWeeks },
                  streak.currentStreakWeeks,
                )
              }}
            </p>
            <p class="flex flex-wrap items-center gap-x-2 text-caption">
              {{ t('home.streak.current') }}
              <span v-if="isPersonalBest" class="inline-flex items-center gap-1 text-goal">
                <Trophy class="size-3.5" aria-hidden="true" />
                {{ t('home.streak.personalBest') }}
              </span>
            </p>
          </div>
        </div>

        <!-- This week -->
        <div class="flex min-w-0 flex-1 flex-col gap-1.5">
          <div
            class="h-2 w-full overflow-hidden rounded-full bg-muted"
            role="progressbar"
            :aria-valuenow="Math.min(streak.currentWeekCount, streak.minPerWeek)"
            aria-valuemin="0"
            :aria-valuemax="streak.minPerWeek"
            :aria-valuetext="weekText"
            :aria-label="t('home.stats.thisWeek')"
          >
            <div
              class="h-full rounded-full transition-all"
              :class="streak.isCurrentWeekMet ? 'bg-goal' : 'bg-brand'"
              :style="{ width: progressWidth }"
            />
          </div>
          <p class="text-hint" data-testid="streak-week">{{ weekText }}</p>
          <p v-if="warning" class="text-hint text-warning" data-testid="streak-at-risk">
            {{ warning }}
          </p>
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

    <ErrorState
      v-else-if="isError"
      class="py-4"
      :title="t('home.streak.loadError')"
      @retry="emit('retry')"
    >
      <template #action="{ retry }">
        <Button variant="outline" @click="retry">{{ t('home.feed.error.retry') }}</Button>
      </template>
    </ErrorState>

    <div v-else class="space-y-3" aria-busy="true">
      <Skeleton class="h-12 w-32" />
      <Skeleton class="h-2 w-full" />
      <Skeleton class="h-4 w-full" />
    </div>
  </Card>
</template>
