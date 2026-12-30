import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { useI18n } from 'vue-i18n'

import type { WeeklyStreak } from '@/features/streaks/types'

/** Whether the days the week has left can still bring it to the target. */
function isTargetInReach(streak: WeeklyStreak): boolean {
  if (streak.targetUnit === 'activities') {
    return true
  }
  const daysLeft = streak.currentWeekDays.filter(
    (day) => day.date >= streak.today && day.activityCount === 0,
  ).length
  return streak.minPerWeek - streak.currentWeekCount <= daysLeft
}

/**
 * How a streak looks and reads, shared by the card and its compact version.
 *
 * @param streak - The reactive streak, or `null`/`undefined` before it is read.
 * @returns The streak's colour class, the text of the current week and the text of a streak at risk.
 */
export function useStreakStatus(streak: MaybeRefOrGetter<WeeklyStreak | null | undefined>) {
  const { t } = useI18n()

  /** Teal while a streak runs, a warning while it is at risk, green once the week is done, and grey without one. */
  const toneClass = computed(() => {
    const shown = toValue(streak)
    if (!shown || shown.currentStreakWeeks === 0) {
      return 'text-muted-foreground'
    }
    if (shown.isCurrentWeekMet) {
      return 'text-goal'
    }
    return shown.isAtRisk ? 'text-warning' : 'text-primary'
  })

  /** How far the current week is towards the target. */
  const weekText = computed(() => {
    const shown = toValue(streak)
    if (!shown) {
      return ''
    }
    const { currentWeekCount: count, minPerWeek: target, targetUnit } = shown
    return shown.isCurrentWeekMet
      ? t(`home.streak.${targetUnit}.met`, { count }, count)
      : t(`home.streak.${targetUnit}.progress`, { done: count, target }, target)
  })

  /** What the current week still needs to keep a streak at risk, or `null` when none is or it is out of reach. */
  const atRiskText = computed(() => {
    const shown = toValue(streak)
    if (!shown?.isAtRisk || !isTargetInReach(shown)) {
      return null
    }
    const remaining = shown.minPerWeek - shown.currentWeekCount
    return t(`home.streak.${shown.targetUnit}.atRisk`, { remaining }, remaining)
  })

  return { toneClass, weekText, atRiskText }
}
