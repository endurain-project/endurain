import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { useI18n } from 'vue-i18n'

import type { WeeklyStreak } from '@/features/streaks/types'

/**
 * How a streak looks and reads, shared by the card and its one-line version.
 *
 * @param streak - The reactive streak, or `null`/`undefined` before it is read.
 * @returns The flame's colour classes, the text of the current week and the text of a streak at risk.
 */
export function useStreakStatus(streak: MaybeRefOrGetter<WeeklyStreak | null | undefined>) {
  const { t } = useI18n()

  /** Lit while a streak runs, a warning while it is at risk, and grey without one. */
  const flameClass = computed(() => {
    const shown = toValue(streak)
    if (!shown || shown.currentStreakWeeks === 0) {
      return 'bg-muted text-muted-foreground'
    }
    return shown.isAtRisk ? 'bg-warning/15 text-warning' : 'bg-brand/15 text-brand'
  })

  /** How far the current week is towards the target. */
  const weekText = computed(() => {
    const shown = toValue(streak)
    if (!shown) {
      return ''
    }
    const count = shown.currentWeekActiveDayCount
    const target = shown.minActiveDaysPerWeek
    return shown.isCurrentWeekMet
      ? t('home.streak.status.met', { count }, count)
      : t('home.streak.status.progress', { days: count, target }, target)
  })

  /** What the current week still needs to keep a streak at risk, or `null` when none is. */
  const atRiskText = computed(() => {
    const shown = toValue(streak)
    if (!shown?.isAtRisk) {
      return null
    }
    const remaining = shown.minActiveDaysPerWeek - shown.currentWeekActiveDayCount
    return t('home.streak.status.atRisk', { remaining }, remaining)
  })

  return { flameClass, weekText, atRiskText }
}
