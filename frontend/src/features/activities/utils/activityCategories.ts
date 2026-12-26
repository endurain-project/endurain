import type { ActivityType } from '../types'
import {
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
} from './activityType'

/**
 * An activity-discipline category, for the search filter and the sections of the type pickers: a
 * stable `value` (also the i18n label leaf under `search.activityCategories`) and a predicate over
 * the activity type.
 *
 * @property value - Stable identifier and i18n label leaf.
 * @property matches - Predicate deciding whether an activity type belongs.
 */
export interface ActivityCategoryFilter {
  value: string
  matches: (activityType: ActivityType) => boolean
}

/**
 * Activity-discipline categories, in display order. A type can be in two (snowshoeing is walking
 * and a winter sport), the more specific one later, or in none.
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

/**
 * A section of an activity type picker.
 *
 * @property labelKey - The i18n key of the section's heading.
 * @property types - The activity types in the section.
 */
export interface ActivityTypeSection {
  labelKey: string
  types: ActivityType[]
}

/**
 * Groups activity types into the sections of a picker, each type in one section.
 *
 * @param types - The activity types to pick from.
 * @returns The sections that hold a type, in display order; the types of no category come last.
 */
export function groupActivityTypes(types: readonly ActivityType[]): ActivityTypeSection[] {
  const categoryOf = (type: ActivityType) =>
    ACTIVITY_CATEGORY_FILTERS.filter((category) => category.matches(type)).pop()
  return [
    ...ACTIVITY_CATEGORY_FILTERS.map((category) => ({
      labelKey: `search.activityCategories.${category.value}`,
      types: types.filter((type) => categoryOf(type) === category),
    })),
    { labelKey: 'home.sports.other', types: types.filter((type) => !categoryOf(type)) },
  ].filter((section) => section.types.length > 0)
}
