import type { ActivitySummary, ActivityType } from '../types'

/**
 * One leg of a multisport activity as the switcher and the legs table name it.
 *
 * @property leg - The leg.
 * @property labelKey - i18n key of the leg's sport label.
 * @property number - The leg's place among the legs of its sport when the sport repeats, else `null`.
 */
export interface LegLabel {
  leg: ActivitySummary
  labelKey: string
  number: number | null
}

/**
 * Names each leg for its sport, numbering in leg order the legs of a sport that repeats, so
 * "Run 1" and "Run 2" of a duathlon, or "Transition 1" and "Transition 2", tell them apart.
 *
 * @param legs - The legs, in leg order.
 * @param labelKeyOf - Resolves the i18n label key of an activity type.
 * @returns One label per leg, in the same order.
 */
export function labelLegs(
  legs: readonly ActivitySummary[],
  labelKeyOf: (type: ActivityType) => string,
): LegLabel[] {
  const totals = new Map<ActivityType, number>()
  for (const leg of legs) {
    totals.set(leg.activityType, (totals.get(leg.activityType) ?? 0) + 1)
  }
  const seen = new Map<ActivityType, number>()
  return legs.map((leg) => {
    const place = (seen.get(leg.activityType) ?? 0) + 1
    seen.set(leg.activityType, place)
    const isNumbered = (totals.get(leg.activityType) ?? 0) > 1
    return { leg, labelKey: labelKeyOf(leg.activityType), number: isNumbered ? place : null }
  })
}
