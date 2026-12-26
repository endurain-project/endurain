import type { ActivityType } from '@/features/activities/types'
import type { GearType } from '@/features/gears/types'

import { activityTypeGearTypes } from '@/features/activities/utils/activityType'

/**
 * A labelled group of activity types whose default gear is chosen together.
 *
 * @property titleKey - i18n key for the group title.
 * @property activityTypes - The activity types of the group, in display order.
 */
export interface DefaultGearGroup {
  titleKey: string
  activityTypes: readonly ActivityType[]
}

/**
 * Every activity type that takes gear, grouped by the gear it is done with. This single source of truth drives both
 * the form layout and the set of gear types to prefetch.
 */
export const DEFAULT_GEAR_GROUPS: readonly DefaultGearGroup[] = [
  {
    titleKey: 'settings.profile.defaultGear.shoeActivities',
    activityTypes: [
      'run',
      'trail_run',
      'track_run',
      'virtual_run',
      'treadmill_run',
      'walk',
      'indoor_walk',
      'hike',
      'mountaineering',
      'snow_shoeing',
    ],
  },
  {
    titleKey: 'settings.profile.defaultGear.bikeActivities',
    activityTypes: [
      'ride',
      'gravel_ride',
      'mtb_ride',
      'commuting_ride',
      'mixed_surface_ride',
      'ebike_ride',
      'ebike_mountain_ride',
      'virtual_ride',
      'indoor_ride',
    ],
  },
  {
    titleKey: 'settings.profile.defaultGear.waterActivities',
    activityTypes: [
      'lap_swimming',
      'open_water_swimming',
      'windsurf',
      'kitesurf',
      'stand_up_paddling',
      'surf',
    ],
  },
  {
    titleKey: 'settings.profile.defaultGear.racquetActivities',
    activityTypes: [
      'tennis',
      'table_tennis',
      'badminton',
      'squash',
      'racquetball',
      'pickleball',
      'padel',
    ],
  },
  {
    titleKey: 'settings.profile.defaultGear.snowActivities',
    activityTypes: ['alpine_ski', 'nordic_ski', 'snowboard'],
  },
]

/**
 * The distinct gear types the default-gear selectors offer, used to prefetch exactly the gear lists the form needs
 * (and no more).
 */
export const DEFAULT_GEAR_TYPES: readonly GearType[] = Array.from(
  new Set(
    DEFAULT_GEAR_GROUPS.flatMap((group) =>
      group.activityTypes.flatMap((type) => activityTypeGearTypes(type)),
    ),
  ),
)
