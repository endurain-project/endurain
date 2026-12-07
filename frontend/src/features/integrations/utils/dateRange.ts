import type { DateRange } from '@/features/integrations/types'

import { todayIsoDate } from '@/utils/datetime'

/**
 * Formats a `Date` as a `YYYY-MM-DD` string using its **local** calendar fields.
 *
 * Reading UTC fields here mixed frames with the local `setDate()` arithmetic
 * below, and made the window exclude today for viewers east of UTC (and include
 * a day that has not happened for those far west).
 */
function toIsoDate(date: Date): string {
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

/**
 * Builds an inclusive date window of the last `days` days, today included
 * (the "retrieve last N days" option).
 *
 * @param days - Number of days in the window; `1` is today alone.
 * @returns The `{ startDate, endDate }` window as `YYYY-MM-DD` strings.
 */
export function daysAgoRange(days: number): DateRange {
  const start = new Date()
  start.setDate(start.getDate() - (days - 1))
  return { startDate: toIsoDate(start), endDate: todayIsoDate() }
}

/**
 * Counts the days in an inclusive date window, both ends included.
 *
 * @param range - The `{ startDate, endDate }` window as `YYYY-MM-DD` strings.
 * @returns The number of calendar days in the window.
 */
export function rangeDayCount(range: DateRange): number {
  return (Date.parse(range.endDate) - Date.parse(range.startDate)) / 86_400_000 + 1
}
