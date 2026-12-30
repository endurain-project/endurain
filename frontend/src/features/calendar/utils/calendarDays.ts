import type { Schemas } from '@/types'
import type { ActivitySummary } from '@/features/activities/types'
import type { TrainingLoadRange } from '@/features/training/types'

import {
  isoToZonedWallClock,
  monthEnd,
  monthStart,
  type PeriodRange,
  shiftDays,
  weekEnd,
  weekStart,
} from '@/utils/datetime'

/** How the values of a week become one: added up, averaged over the days that have one, or the last one. */
export type WeekTotal = 'sum' | 'average' | 'last'

/**
 * The whole weeks that cover a month.
 *
 * @param month - The month as `YYYY-MM`.
 * @param firstDayOfWeek - The user's first weekday.
 * @returns The weeks, each as its seven `YYYY-MM-DD` days.
 */
export function calendarWeeks(month: string, firstDayOfWeek: Schemas['WeekDay']): string[][] {
  const last = weekEnd(monthEnd(month), firstDayOfWeek)
  const weeks: string[][] = []
  for (
    let start = weekStart(monthStart(month), firstDayOfWeek);
    start <= last;
    start = shiftDays(start, 7)
  ) {
    weeks.push(Array.from({ length: 7 }, (_, day) => shiftDays(start, day)))
  }
  return weeks
}

/**
 * The day an activity belongs to: the one its athlete's clock showed when it started. Without a recorded timezone it is
 * read in UTC, as the server does when it filters by date.
 *
 * @param activity - The activity.
 * @returns The day as `YYYY-MM-DD`, or `null` when the start is unknown.
 */
export function activityDay(
  activity: Pick<ActivitySummary, 'startTime' | 'timezone'>,
): string | null {
  if (!activity.startTime) return null
  return isoToZonedWallClock(activity.startTime, activity.timezone ?? 'UTC')?.date ?? null
}

/**
 * Groups activities by the day they belong to.
 *
 * @param activities - The activities, in the order each day lists them.
 * @returns The activities of each day that has any.
 */
export function groupByDay(activities: readonly ActivitySummary[]): Map<string, ActivitySummary[]> {
  const days = new Map<string, ActivitySummary[]>()
  for (const activity of activities) {
    const day = activityDay(activity)
    if (day === null) continue
    const list = days.get(day)
    if (list) list.push(activity)
    else days.set(day, [activity])
  }
  return days
}

/**
 * Sums up a metric over a week.
 *
 * @param values - The metric's value on each day that has one.
 * @param week - The days of the week, in order.
 * @param total - How the values become one.
 * @returns The week's value, or `null` when no day has one.
 */
export function weekValue(
  values: ReadonlyMap<string, number>,
  week: readonly string[],
  total: WeekTotal,
): number | null {
  const found = week.flatMap((day) => values.get(day) ?? [])
  if (found.length === 0) return null
  if (total === 'last') return found[found.length - 1]!
  const sum = found.reduce((all, value) => all + value, 0)
  return total === 'sum' ? sum : sum / found.length
}

/**
 * The training load window that covers a range. The server refuses one that starts or ends after today on the user's own
 * clock, which may be a day behind the browser's, so a range that reaches yesterday is left open at its end.
 *
 * @param range - The days to cover.
 * @param today - The browser's `YYYY-MM-DD` today.
 * @returns The window to ask for.
 */
export function loadWindow({ startDate, endDate }: PeriodRange, today: string): TrainingLoadRange {
  const yesterday = shiftDays(today, -1)
  return endDate < yesterday
    ? { startDate, endDate }
    : { startDate: startDate < yesterday ? startDate : yesterday }
}
