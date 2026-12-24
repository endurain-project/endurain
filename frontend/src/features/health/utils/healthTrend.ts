import type { HealthChartPoint } from '@/features/health/types'

import { shiftDays } from '@/utils/datetime'

/**
 * Lays a daily chart series out over the days ending today, so a day without a record stays a gap
 * instead of pulling its neighbours together.
 *
 * @param points - The series' daily points, in any order.
 * @param today - The `YYYY-MM-DD` last day.
 * @param days - How many days the result spans, today included.
 * @returns One value per day, oldest first; `null` for a day without a point.
 */
export function dailyValues(
  points: readonly HealthChartPoint[],
  today: string,
  days: number,
): (number | null)[] {
  const byDate = new Map(points.map((point) => [point.date, point.value]))
  return Array.from(
    { length: days },
    (_, index) => byDate.get(shiftDays(today, index - days + 1)) ?? null,
  )
}
