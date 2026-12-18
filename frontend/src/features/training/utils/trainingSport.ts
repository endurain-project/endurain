import type { TrainingSport } from '@/features/training/types'

import { TRAINING_SPORTS } from '@/features/training/constants'

/**
 * Reads a sport from a query key entry, so a query fetches the sport of its own key rather than a
 * selection that may have moved since the key was made.
 *
 * @param value - The key entry: a sport, or anything else (`all`, absent) for all sports.
 * @returns The sport, or `null` for all sports.
 */
export function trainingSportOf(value: unknown): TrainingSport | null {
  return TRAINING_SPORTS.find((sport) => sport === value) ?? null
}
