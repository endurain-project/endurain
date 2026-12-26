/**
 * Sub-type filters for the search view: the activity categories, which the
 * server filters as the list of types each one covers, and the gear-type
 * filter, applied to the gear results. The categories are built on the shared,
 * unit-tested `activityType` predicates so the groupings stay in lock-step with
 * the rest of the app. Kept as pure functions (no Vue, no i18n) so they are
 * trivial to test and reuse.
 */

import type { ActivityType } from '@/features/activities/types'
import type { GearType } from '@/features/gears/types'

import {
  ACTIVITY_TYPE_LABEL_KEYS,
  activityTypeIsClimbing,
  activityTypeIsCycling,
  activityTypeIsFitness,
  activityTypeIsIceSkating,
  activityTypeIsKitesurf,
  activityTypeIsMountaineering,
  activityTypeIsMultisport,
  activityTypeIsRacquet,
  activityTypeIsRowing,
  activityTypeIsRunning,
  activityTypeIsSailing,
  activityTypeIsSkating,
  activityTypeIsSnowboarding,
  activityTypeIsSnowSkiing,
  activityTypeIsStandUpPaddling,
  activityTypeIsSurf,
  activityTypeIsSwimming,
  activityTypeIsWalking,
  activityTypeIsWindsurf,
  isActivityType,
} from '@/features/activities/utils/activityType'

/** Sentinel category meaning "no activity filter" (show every type). */
export const ALL_ACTIVITY_CATEGORIES = 'all'

/** Sentinel gear type meaning "no gear filter" (show every gear type). */
export const ALL_GEAR_TYPES = 'all'

/**
 * A selectable activity-discipline filter for the search view: a stable `value`
 * (also the i18n label leaf under `search.activityCategories`) and a predicate
 * over the activity type. Built on the shared `activityType` predicates
 * so the families stay consistent with the rest of the app.
 *
 * @property value - Stable identifier and i18n label leaf.
 * @property matches - Predicate deciding whether an activity type belongs.
 */
export interface ActivityCategoryFilter {
  value: string
  matches: (activityType: ActivityType) => boolean
}

/**
 * Activity-discipline filters, in display order (excluding the "all" option).
 * Grouped into families rather than exposing every raw type: the niche types
 * remain reachable via the unfiltered "all" option.
 */
export const ACTIVITY_CATEGORY_FILTERS: readonly ActivityCategoryFilter[] = [
  { value: 'running', matches: activityTypeIsRunning },
  { value: 'cycling', matches: activityTypeIsCycling },
  { value: 'swimming', matches: activityTypeIsSwimming },
  { value: 'walking', matches: activityTypeIsWalking },
  {
    value: 'climbing',
    matches: (type) => activityTypeIsClimbing(type) || activityTypeIsMountaineering(type),
  },
  { value: 'racquet', matches: activityTypeIsRacquet },
  { value: 'rowing', matches: activityTypeIsRowing },
  {
    value: 'winterSports',
    matches: (type) =>
      activityTypeIsSnowSkiing(type) ||
      activityTypeIsSnowboarding(type) ||
      activityTypeIsIceSkating(type),
  },
  {
    value: 'waterSports',
    matches: (type) =>
      activityTypeIsWindsurf(type) ||
      activityTypeIsKitesurf(type) ||
      activityTypeIsSailing(type) ||
      activityTypeIsStandUpPaddling(type) ||
      activityTypeIsSurf(type),
  },
  { value: 'skating', matches: activityTypeIsSkating },
  { value: 'fitness', matches: activityTypeIsFitness },
  { value: 'multisport', matches: activityTypeIsMultisport },
]

/** Category lookup by `value`, built once for O(1) filtering. */
const CATEGORY_BY_VALUE = new Map(ACTIVITY_CATEGORY_FILTERS.map((filter) => [filter.value, filter]))

/** Every activity type, in the order the app defines them. */
const ALL_TYPES = Object.keys(ACTIVITY_TYPE_LABEL_KEYS).filter(isActivityType)

/**
 * Lists the activity types a discipline category covers, for the list's `type`
 * filter. The {@link ALL_ACTIVITY_CATEGORIES} sentinel (or any unknown value)
 * lists none, which filters nothing.
 *
 * @param category - The selected category value.
 * @returns The types in the category, empty for no type filter.
 */
export function activityTypesInCategory(category: string): ActivityType[] {
  const filter = CATEGORY_BY_VALUE.get(category)
  return filter ? ALL_TYPES.filter(filter.matches) : []
}

/**
 * Narrows gears to a single gear type. The {@link ALL_GEAR_TYPES} sentinel
 * returns a copy of the list unfiltered.
 *
 * @param gears - The gears to filter.
 * @param gearType - The selected gear type, or {@link ALL_GEAR_TYPES}.
 * @returns A new array of the gears of the chosen type.
 */
export function filterGearsByType<T extends { gearType: GearType }>(
  gears: readonly T[],
  gearType: GearType | typeof ALL_GEAR_TYPES,
): T[] {
  if (gearType === ALL_GEAR_TYPES) {
    return gears.slice()
  }
  return gears.filter((gear) => gear.gearType === gearType)
}
