import type { TrainingLoadRange } from '@/features/training/types'

import { shiftDays } from '@/utils/datetime'

/** The windows the training load charts offer, in display order. */
export const LOAD_RANGES = ['weeks6', 'months3', 'year1'] as const

/** One of the {@link LOAD_RANGES}. */
export type LoadRangeKey = (typeof LOAD_RANGES)[number]

/** How many days each window spans, today included. */
const WINDOW_DAYS: Record<LoadRangeKey, number> = { weeks6: 42, months3: 90, year1: 365 }

/**
 * The window that ends today and spans the named number of days.
 *
 * @param key - Which window.
 * @param today - ISO local date that counts as today.
 * @returns The window's first date.
 */
export function loadRangeFor(key: LoadRangeKey, today: string): TrainingLoadRange {
  return { startDate: shiftDays(today, -(WINDOW_DAYS[key] - 1)) }
}
