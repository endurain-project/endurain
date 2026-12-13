/**
 * Checks of the heatmap's date filters. A date field holds complete but absurd
 * dates while a year is being typed (`0002-05-01`), and its `min` and `max` do
 * not stop typed values.
 */

import type { HeatmapFilters } from '@/features/heatmap/types'

/** First local date the backend accepts. */
const MIN_DATE = '1900-01-01'
/** Last local date the backend accepts. */
const MAX_DATE = '9998-12-31'

/**
 * Tells whether a date range can be asked for.
 *
 * @param dates - The first and last date to include (`YYYY-MM-DD`), each null when not set.
 * @returns True when each date set is one the backend accepts and the first is not after the last.
 */
export function hasUsableDates({
  startDate,
  endDate,
}: Pick<HeatmapFilters, 'startDate' | 'endDate'>): boolean {
  const start = startDate ?? MIN_DATE
  const end = endDate ?? MAX_DATE
  return MIN_DATE <= start && start <= end && end <= MAX_DATE
}
