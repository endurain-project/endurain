import {
  Activity as ActivityIcon,
  Bike,
  Dumbbell,
  Footprints,
  Mountain,
  MountainSnow,
  Route,
  Sailboat,
  Snowflake,
  Waves,
  Wind,
  type LucideIcon,
} from '@lucide/vue'

import { getScalarQueryString } from '@/composables/useRouteQuery'
import type { GearType } from '@/features/gears/types'
import { GEAR_TYPE } from '@/features/gears/utils/gearType'

import type { ActivityBadgeType } from '@/components/ui/activity-type-badge'

import type { ActivityType } from '../types'

/**
 * Maps each backend activity type to its i18n label key under the
 * `activities.types` namespace.
 */
export const ACTIVITY_TYPE_LABEL_KEYS: Record<ActivityType, string> = {
  run: 'activities.types.run',
  trail_run: 'activities.types.trailRun',
  virtual_run: 'activities.types.virtualRun',
  ride: 'activities.types.ride',
  gravel_ride: 'activities.types.gravelRide',
  mtb_ride: 'activities.types.mtbRide',
  virtual_ride: 'activities.types.virtualRide',
  lap_swimming: 'activities.types.lapSwimming',
  open_water_swimming: 'activities.types.openWaterSwimming',
  workout: 'activities.types.workout',
  walk: 'activities.types.walk',
  hike: 'activities.types.hike',
  rowing: 'activities.types.rowing',
  yoga: 'activities.types.yoga',
  alpine_ski: 'activities.types.alpineSki',
  nordic_ski: 'activities.types.nordicSki',
  snowboard: 'activities.types.snowboard',
  transition: 'activities.types.transition',
  strength_training: 'activities.types.strengthTraining',
  crossfit: 'activities.types.crossfit',
  tennis: 'activities.types.tennis',
  table_tennis: 'activities.types.tableTennis',
  badminton: 'activities.types.badminton',
  squash: 'activities.types.squash',
  racquetball: 'activities.types.racquetball',
  pickleball: 'activities.types.pickleball',
  commuting_ride: 'activities.types.commutingRide',
  indoor_ride: 'activities.types.indoorRide',
  mixed_surface_ride: 'activities.types.mixedSurfaceRide',
  windsurf: 'activities.types.windsurf',
  indoor_walk: 'activities.types.indoorWalk',
  stand_up_paddling: 'activities.types.standUpPaddling',
  surf: 'activities.types.surf',
  track_run: 'activities.types.trackRun',
  ebike_ride: 'activities.types.ebikeRide',
  ebike_mountain_ride: 'activities.types.ebikeMountainRide',
  ice_skate: 'activities.types.iceSkate',
  soccer: 'activities.types.soccer',
  padel: 'activities.types.padel',
  treadmill_run: 'activities.types.treadmillRun',
  cardio_training: 'activities.types.cardioTraining',
  kayaking: 'activities.types.kayaking',
  sailing: 'activities.types.sailing',
  snow_shoeing: 'activities.types.snowShoeing',
  inline_skating: 'activities.types.inlineSkating',
  hiit: 'activities.types.hiit',
  jump_rope: 'activities.types.jumpRope',
  multisport: 'activities.types.multisport',
  rock_climbing: 'activities.types.rockClimbing',
  indoor_climbing: 'activities.types.indoorClimbing',
  bouldering: 'activities.types.bouldering',
  mountaineering: 'activities.types.mountaineering',
  kitesurf: 'activities.types.kitesurf',
}

/**
 * Narrows a string to a backend activity type.
 *
 * @param value - Any string, such as a route query value.
 * @returns Whether the value is an activity type the backend knows.
 */
export function isActivityType(value: string): value is ActivityType {
  return Object.prototype.hasOwnProperty.call(ACTIVITY_TYPE_LABEL_KEYS, value)
}

/**
 * Parses an activity type filter query param, where the empty string represents all types.
 *
 * @param value - Raw route query value.
 * @returns The activity type, or the empty string when absent or unknown.
 */
export function parseActivityTypeFilterQuery(value: unknown): ActivityType | '' {
  const raw = getScalarQueryString(value)
  return isActivityType(raw) ? raw : ''
}

const RUNNING_TYPES = new Set<ActivityType>([
  'run',
  'trail_run',
  'virtual_run',
  'track_run',
  'treadmill_run',
])
const CYCLING_TYPES = new Set<ActivityType>([
  'ride',
  'gravel_ride',
  'mtb_ride',
  'virtual_ride',
  'commuting_ride',
  'indoor_ride',
  'mixed_surface_ride',
  'ebike_ride',
  'ebike_mountain_ride',
])
const SWIMMING_TYPES = new Set<ActivityType>(['lap_swimming', 'open_water_swimming'])
// 44 (snowshoeing) is intentionally in both walking and snow groups: it is paced like walking but uses snow gear.
const WALKING_TYPES = new Set<ActivityType>([
  'walk',
  'hike',
  'indoor_walk',
  'snow_shoeing',
  'mountaineering',
])
const CLIMBING_TYPES = new Set<ActivityType>(['rock_climbing', 'indoor_climbing', 'bouldering'])
const RACQUET_TYPES = new Set<ActivityType>([
  'tennis',
  'table_tennis',
  'badminton',
  'squash',
  'racquetball',
  'pickleball',
  'padel',
])
const ROWING_TYPES = new Set<ActivityType>(['rowing', 'kayaking'])
const SNOW_SKIING_TYPES = new Set<ActivityType>(['alpine_ski', 'nordic_ski', 'snow_shoeing'])
const FITNESS_TYPES = new Set<ActivityType>([
  'workout',
  'yoga',
  'strength_training',
  'crossfit',
  'cardio_training',
  'hiit',
  'jump_rope',
])

const MULTISPORT_TYPE: ActivityType = 'multisport'
const MOUNTAINEERING_TYPE: ActivityType = 'mountaineering'
const SNOWBOARD_TYPE: ActivityType = 'snowboard'
const WINDSURF_TYPE: ActivityType = 'windsurf'
const SAILING_TYPE: ActivityType = 'sailing'
const STAND_UP_PADDLING_TYPE: ActivityType = 'stand_up_paddling'
const SURF_TYPE: ActivityType = 'surf'
const KITESURF_TYPE: ActivityType = 'kitesurf'
const SKATING_TYPE: ActivityType = 'inline_skating'
const ICE_SKATING_TYPE: ActivityType = 'ice_skate'
const JUMP_ROPE_TYPE: ActivityType = 'jump_rope'
const VIRTUAL_TYPES = new Set<ActivityType>(['virtual_run', 'virtual_ride'])

/** @returns Whether the type is a running discipline. */
export function activityTypeIsRunning(type: ActivityType): boolean {
  return RUNNING_TYPES.has(type)
}

/** @returns Whether the type is a cycling discipline. */
export function activityTypeIsCycling(type: ActivityType): boolean {
  return CYCLING_TYPES.has(type)
}

/** @returns Whether the type is a swimming discipline. */
export function activityTypeIsSwimming(type: ActivityType): boolean {
  return SWIMMING_TYPES.has(type)
}

/** @returns Whether the type is a walking/hiking discipline. */
export function activityTypeIsWalking(type: ActivityType): boolean {
  return WALKING_TYPES.has(type)
}

/** @returns Whether the type is rock climbing, indoor climbing or bouldering. */
export function activityTypeIsClimbing(type: ActivityType): boolean {
  return CLIMBING_TYPES.has(type)
}

/** @returns Whether the type is mountaineering. */
export function activityTypeIsMountaineering(type: ActivityType): boolean {
  return type === MOUNTAINEERING_TYPE
}

/** @returns Whether the type is a racquet sport. */
export function activityTypeIsRacquet(type: ActivityType): boolean {
  return RACQUET_TYPES.has(type)
}

/** @returns Whether the type is a gym or fitness session (workout, strength, yoga, HIIT, ...). */
export function activityTypeIsFitness(type: ActivityType): boolean {
  return FITNESS_TYPES.has(type)
}

/** @returns Whether the type is a multisport activity, the parent of its legs. */
export function activityTypeIsMultisport(type: ActivityType): boolean {
  return type === MULTISPORT_TYPE
}

/** @returns Whether the type is a rowing/kayaking discipline. */
export function activityTypeIsRowing(type: ActivityType): boolean {
  return ROWING_TYPES.has(type)
}

/** @returns Whether the type is stand-up paddleboarding. */
export function activityTypeIsStandUpPaddling(type: ActivityType): boolean {
  return type === STAND_UP_PADDLING_TYPE
}

/** @returns Whether the type is sailing. */
export function activityTypeIsSailing(type: ActivityType): boolean {
  return type === SAILING_TYPE
}

/** @returns Whether the type is windsurfing. */
export function activityTypeIsWindsurf(type: ActivityType): boolean {
  return type === WINDSURF_TYPE
}

/** @returns Whether the type is surfing. */
export function activityTypeIsSurf(type: ActivityType): boolean {
  return type === SURF_TYPE
}

/** @returns Whether the type is kitesurfing. */
export function activityTypeIsKitesurf(type: ActivityType): boolean {
  return type === KITESURF_TYPE
}

/** @returns Whether the type is snow skiing or snowshoeing. */
export function activityTypeIsSnowSkiing(type: ActivityType): boolean {
  return SNOW_SKIING_TYPES.has(type)
}

/** @returns Whether the type is snowboarding. */
export function activityTypeIsSnowboarding(type: ActivityType): boolean {
  return type === SNOWBOARD_TYPE
}

/** @returns Whether the type is inline skating. */
export function activityTypeIsSkating(type: ActivityType): boolean {
  return type === SKATING_TYPE
}

/** @returns Whether the type is ice skating. */
export function activityTypeIsIceSkating(type: ActivityType): boolean {
  return type === ICE_SKATING_TYPE
}

/** @returns Whether the type is jump rope (total cycles = total jumps). */
export function activityTypeIsJumpRope(type: ActivityType): boolean {
  return type === JUMP_ROPE_TYPE
}

/**
 * Resolves the i18n key for a lap's cycle-count column header. FIT stores a
 * generic `total_cycles`, but its real-world meaning is sport-specific:
 * strokes (rowing/paddling/swimming), pedal revolutions (cycling), strides
 * (running/walking — one cycle is a stride, i.e. two steps, not one step), or
 * jumps (jump rope). Falls back to the generic "cycles" label.
 *
 * @param type - The activity type.
 * @returns The i18n key under `activities.laps`.
 */
export function lapCyclesLabelKey(type: ActivityType): string {
  if (
    activityTypeIsRowing(type) ||
    activityTypeIsStandUpPaddling(type) ||
    activityTypeIsSwimming(type)
  ) {
    return 'activities.laps.strokes'
  }
  if (activityTypeIsCycling(type)) {
    return 'activities.laps.revolutions'
  }
  if (activityTypeIsRunning(type) || activityTypeIsWalking(type)) {
    return 'activities.laps.strides'
  }
  if (activityTypeIsJumpRope(type)) {
    return 'activities.laps.jumps'
  }
  return 'activities.laps.cycles'
}

/**
 * The gear types each activity type takes, in display order. An activity carries at most one gear of each; a type
 * that is not listed takes no gear. Mirrors the backend's `GEAR_TYPES_BY_ACTIVITY_TYPE`, which refuses anything else.
 */
const GEAR_TYPES_BY_ACTIVITY_TYPE: Partial<Record<ActivityType, readonly GearType[]>> = {
  run: [GEAR_TYPE.SHOES],
  trail_run: [GEAR_TYPE.SHOES],
  track_run: [GEAR_TYPE.SHOES],
  walk: [GEAR_TYPE.SHOES],
  hike: [GEAR_TYPE.SHOES],
  mountaineering: [GEAR_TYPE.SHOES],
  snow_shoeing: [GEAR_TYPE.SHOES],
  virtual_run: [GEAR_TYPE.SHOES, GEAR_TYPE.TREADMILL],
  treadmill_run: [GEAR_TYPE.SHOES, GEAR_TYPE.TREADMILL],
  indoor_walk: [GEAR_TYPE.SHOES, GEAR_TYPE.TREADMILL],
  ride: [GEAR_TYPE.BICYCLE],
  gravel_ride: [GEAR_TYPE.BICYCLE],
  mtb_ride: [GEAR_TYPE.BICYCLE],
  commuting_ride: [GEAR_TYPE.BICYCLE],
  mixed_surface_ride: [GEAR_TYPE.BICYCLE],
  ebike_ride: [GEAR_TYPE.BICYCLE],
  ebike_mountain_ride: [GEAR_TYPE.BICYCLE],
  virtual_ride: [GEAR_TYPE.BICYCLE, GEAR_TYPE.BIKE_TRAINER],
  indoor_ride: [GEAR_TYPE.BICYCLE, GEAR_TYPE.BIKE_TRAINER],
  lap_swimming: [GEAR_TYPE.WETSUIT],
  open_water_swimming: [GEAR_TYPE.WETSUIT],
  tennis: [GEAR_TYPE.RACQUET],
  table_tennis: [GEAR_TYPE.RACQUET],
  badminton: [GEAR_TYPE.RACQUET],
  squash: [GEAR_TYPE.RACQUET],
  racquetball: [GEAR_TYPE.RACQUET],
  pickleball: [GEAR_TYPE.RACQUET],
  padel: [GEAR_TYPE.RACQUET],
  alpine_ski: [GEAR_TYPE.SKIS],
  nordic_ski: [GEAR_TYPE.SKIS],
  snowboard: [GEAR_TYPE.SNOWBOARD],
  windsurf: [GEAR_TYPE.WINDSURF],
  stand_up_paddling: [GEAR_TYPE.WATER_SPORTS_BOARD],
  surf: [GEAR_TYPE.WATER_SPORTS_BOARD],
  kitesurf: [GEAR_TYPE.WATER_SPORTS_BOARD],
}

/**
 * Lists the gear types an activity type takes, one gear of each at most.
 *
 * @param type - The activity type.
 * @returns The gear types, in display order; empty when the activity type takes no gear.
 */
export function activityTypeGearTypes(type: ActivityType): readonly GearType[] {
  return GEAR_TYPES_BY_ACTIVITY_TYPE[type] ?? []
}

/** @returns Whether the type is a virtual run/ride (shows a "virtual" badge). */
export function activityTypeIsVirtual(type: ActivityType): boolean {
  return VIRTUAL_TYPES.has(type)
}

/**
 * Whether speed should be expressed in knots (marine sports), overriding the
 * user's metric/imperial preference.
 *
 * @param type - The activity type.
 * @returns Whether knots apply.
 */
export function activityTypeUsesKnots(type: ActivityType): boolean {
  return activityTypeIsSailing(type) || activityTypeIsWindsurf(type) || activityTypeIsKitesurf(type)
}

/**
 * Whether the sport takes place on water, where elevation is only sensor noise.
 *
 * @param type - The activity type.
 * @returns Whether the type is a water sport.
 */
export function activityTypeIsOnWater(type: ActivityType): boolean {
  return (
    activityTypeIsSwimming(type) ||
    activityTypeIsRowing(type) ||
    activityTypeIsStandUpPaddling(type) ||
    activityTypeIsSurf(type) ||
    activityTypeIsSailing(type) ||
    activityTypeIsWindsurf(type) ||
    activityTypeIsKitesurf(type)
  )
}

/**
 * Whether the activity is primarily distance-paced (pace metric) rather than
 * speed-based.
 *
 * @param type - The activity type.
 * @returns Whether pace (not speed) is the headline tempo metric.
 */
export function activityTypeUsesPace(type: ActivityType): boolean {
  return (
    activityTypeIsRunning(type) ||
    activityTypeIsWalking(type) ||
    activityTypeIsSwimming(type) ||
    activityTypeIsRowing(type) ||
    activityTypeIsStandUpPaddling(type)
  )
}

/**
 * Activity types with no meaningful distance (gym/structured/indoor sessions):
 * workout, yoga, transition, strength, crossfit, cardio, HIIT, jump rope, indoor climbing, bouldering.
 * Racquet sports are also non-distance (handled via {@link activityTypeIsRacquet}).
 */
const NON_DISTANCE_TYPES = new Set<ActivityType>([
  'workout',
  'yoga',
  'transition',
  'strength_training',
  'crossfit',
  'cardio_training',
  'hiit',
  'jump_rope',
  'indoor_climbing',
  'bouldering',
])

/**
 * Whether an activity is distance-based (shows distance/pace/elevation) versus
 * a non-distance session (gym/strength/racquet).
 *
 * @param type - The activity type.
 * @returns Whether the activity is distance-based.
 */
export function activityTypeIsDistanceBased(type: ActivityType): boolean {
  return !NON_DISTANCE_TYPES.has(type) && !activityTypeIsRacquet(type)
}

/**
 * Maps an activity type to one of the badge colour categories the
 * {@link ActivityTypeBadge} primitive supports.
 *
 * @param type - The activity type.
 * @returns The badge colour category.
 */
export function activityBadgeCategory(type: ActivityType): ActivityBadgeType {
  if (activityTypeIsRunning(type)) {
    return 'running'
  }
  if (activityTypeIsCycling(type)) {
    return 'cycling'
  }
  if (activityTypeIsSwimming(type)) {
    return 'swimming'
  }
  if (activityTypeIsWalking(type)) {
    return 'hiking'
  }
  if (activityTypeIsMultisport(type)) {
    return 'multisport'
  }
  return 'other'
}

/**
 * Resolves the Lucide icon representing an activity type. Falls back to a
 * generic activity glyph for unmapped types.
 *
 * @param type - The activity type.
 * @returns The icon component.
 */
export function activityTypeIcon(type: ActivityType): LucideIcon {
  if (activityTypeIsMultisport(type)) {
    return Route
  }
  if (activityTypeIsClimbing(type) || activityTypeIsMountaineering(type)) {
    return Mountain
  }
  if (activityTypeIsRunning(type) || activityTypeIsWalking(type)) {
    return Footprints
  }
  if (activityTypeIsCycling(type)) {
    return Bike
  }
  if (
    activityTypeIsSwimming(type) ||
    activityTypeIsRowing(type) ||
    activityTypeIsStandUpPaddling(type) ||
    activityTypeIsSurf(type)
  ) {
    return Waves
  }
  if (activityTypeIsSailing(type)) {
    return Sailboat
  }
  if (activityTypeIsWindsurf(type) || activityTypeIsKitesurf(type)) {
    return Wind
  }
  if (activityTypeIsSnowSkiing(type)) {
    return MountainSnow
  }
  if (activityTypeIsSnowboarding(type)) {
    return Snowflake
  }
  if (activityTypeIsRacquet(type)) {
    return Dumbbell
  }
  return ActivityIcon
}

/** Presentation bundle for an activity type. */
export interface ActivityTypePresentation {
  /** i18n key for the localized type label. */
  labelKey: string
  /** Badge colour category. */
  badge: ActivityBadgeType
  /** Lucide icon component. */
  icon: LucideIcon
}

/**
 * Bundles the label key, badge category, and icon for an activity type so views
 * resolve all three from one call.
 *
 * @param type - The activity type.
 * @returns The presentation bundle.
 */
export function presentActivityType(type: ActivityType): ActivityTypePresentation {
  return {
    labelKey: ACTIVITY_TYPE_LABEL_KEYS[type] ?? 'activities.types.workout',
    badge: activityBadgeCategory(type),
    icon: activityTypeIcon(type),
  }
}

/**
 * Sorts activity types alphabetically by their translated label.
 *
 * @param codes - Activity types.
 * @param t - The vue-i18n translate function.
 * @param locale - The active locale, whose collation rules order the labels.
 * @returns A new array of the codes ordered by localized label.
 */
export function sortActivityTypesByLabel(
  types: readonly ActivityType[],
  t: (key: string) => string,
  locale: string,
): ActivityType[] {
  const collator = new Intl.Collator(locale)
  const labels = new Map(types.map((type) => [type, t(presentActivityType(type).labelKey)]))
  return [...types].sort((a, b) => collator.compare(labels.get(a)!, labels.get(b)!))
}
