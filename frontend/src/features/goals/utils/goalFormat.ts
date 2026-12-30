import {
  Bike,
  Dumbbell,
  Footprints,
  HeartPulse,
  PersonStanding,
  Waves,
  type LucideIcon,
} from '@lucide/vue'

import type { ActivityType } from '@/features/activities/types'
import type { GoalActivityType, GoalInterval, GoalMetric } from '@/features/goals/types'
import type { UnitKey } from '@/i18n'
import type { Schemas } from '@/types'

import {
  displayToDistanceMeters,
  distanceToDisplay,
  distanceUnitLabel,
} from '@/features/activities/utils/format'

/** Metres in one foot (exact), used for elevation conversions. */
const METERS_PER_FOOT = 0.3048

/** Seconds in one hour, used for duration conversions. */
const SECONDS_PER_HOUR = 3600

/** Seconds in one minute, used for duration conversions. */
const SECONDS_PER_MINUTE = 60

/** Rounds a value to at most two decimal places. */
function round2(value: number): number {
  return Math.round(value * 100) / 100
}

/** A representative activity type for each goal activity type, deciding its icon and units. */
export const GOAL_ACTIVITY_TYPE: Record<GoalActivityType, ActivityType> = {
  run: 'run',
  bike: 'ride',
  swim: 'lap_swimming',
  walk: 'walk',
  strength: 'strength_training',
  cardio: 'cardio_training',
}

/**
 * Resolves the unit a goal's distance is shown and entered in.
 *
 * @param activityType - The activity the goal applies to.
 * @param units - The user's measurement system.
 * @returns The unit key: metres or yards for swimming, km or miles otherwise.
 */
export function goalDistanceUnit(activityType: GoalActivityType, units: Schemas['Units']): UnitKey {
  return distanceUnitLabel(GOAL_ACTIVITY_TYPE[activityType], units)
}

/**
 * Converts a stored distance in metres to the unit {@link goalDistanceUnit} names.
 *
 * @param meters - Distance in metres.
 * @param activityType - The activity the goal applies to.
 * @param units - The user's measurement system.
 * @returns The distance, rounded whole for swimming and to two decimals otherwise.
 */
export function metersToDistanceValue(
  meters: number,
  activityType: GoalActivityType,
  units: Schemas['Units'],
): number {
  const value = distanceToDisplay(meters, GOAL_ACTIVITY_TYPE[activityType], units)
  return activityType === 'swim' ? Math.round(value) : round2(value)
}

/**
 * Converts a distance in the unit {@link goalDistanceUnit} names back to the backend's base unit (metres).
 *
 * @param value - Distance in the goal's display unit.
 * @param activityType - The activity the goal applies to.
 * @param units - The user's measurement system.
 * @returns The distance in whole metres.
 */
export function distanceValueToMeters(
  value: number,
  activityType: GoalActivityType,
  units: Schemas['Units'],
): number {
  return Math.round(displayToDistanceMeters(value, GOAL_ACTIVITY_TYPE[activityType], units))
}

/**
 * Converts a stored elevation in metres to the user's display unit.
 *
 * @param meters - Elevation in metres.
 * @param units - The user's measurement system.
 * @returns The elevation in metres (metric) or feet (imperial), rounded whole.
 */
export function metersToElevationValue(meters: number, units: Schemas['Units']): number {
  const value = units === 'imperial' ? meters / METERS_PER_FOOT : meters
  return Math.round(value)
}

/**
 * Converts a display elevation back to the backend's base unit (metres).
 *
 * @param value - Elevation in the user's display unit (metres or feet).
 * @param units - The user's measurement system.
 * @returns The elevation in whole metres.
 */
export function elevationValueToMeters(value: number, units: Schemas['Units']): number {
  return Math.round(units === 'imperial' ? value * METERS_PER_FOOT : value)
}

/**
 * Combines hours and minutes into a total duration in seconds.
 *
 * @param hours - Whole hours.
 * @param minutes - Whole minutes.
 * @returns The total duration in seconds.
 */
export function hoursMinutesToSeconds(hours: number, minutes: number): number {
  return Math.max(
    0,
    Math.round(hours) * SECONDS_PER_HOUR + Math.round(minutes) * SECONDS_PER_MINUTE,
  )
}

/** Recurrence intervals in display order, shared by the goal form and filters. */
export const GOAL_INTERVALS: readonly GoalInterval[] = ['daily', 'weekly', 'monthly', 'yearly']

/** Activity types in display order, shared by the goal form and filters. */
export const GOAL_ACTIVITY_TYPES: readonly GoalActivityType[] = [
  'run',
  'bike',
  'swim',
  'walk',
  'strength',
  'cardio',
]

/** Goal metrics in display order, shared by the goal form and filters. */
export const GOAL_METRICS: readonly GoalMetric[] = [
  'calories',
  'activities',
  'distance',
  'elevation',
  'duration',
]

/** i18n label keys for each recurrence interval. */
export const INTERVAL_LABEL_KEYS: Record<GoalInterval, string> = {
  daily: 'settings.goals.interval.daily',
  weekly: 'settings.goals.interval.weekly',
  monthly: 'settings.goals.interval.monthly',
  yearly: 'settings.goals.interval.yearly',
}

/** i18n label keys for each activity type. */
export const ACTIVITY_TYPE_LABEL_KEYS: Record<GoalActivityType, string> = {
  run: 'settings.goals.activityType.run',
  bike: 'settings.goals.activityType.bike',
  swim: 'settings.goals.activityType.swim',
  walk: 'settings.goals.activityType.walk',
  strength: 'settings.goals.activityType.strength',
  cardio: 'settings.goals.activityType.cardio',
}

/** i18n label keys for each goal metric. */
export const GOAL_METRIC_LABEL_KEYS: Record<GoalMetric, string> = {
  calories: 'settings.goals.metric.calories',
  activities: 'settings.goals.metric.activities',
  distance: 'settings.goals.metric.distance',
  elevation: 'settings.goals.metric.elevation',
  duration: 'settings.goals.metric.duration',
}

/** Lucide icon for each activity type, shown on the goal row. */
export const ACTIVITY_TYPE_ICONS: Record<GoalActivityType, LucideIcon> = {
  run: Footprints,
  bike: Bike,
  swim: Waves,
  walk: PersonStanding,
  strength: Dumbbell,
  cardio: HeartPulse,
}
