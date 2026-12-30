import type { UnitKey } from '@/i18n'
import type { Schemas } from '@/types'

import type { ActivityType, PoolLengthUnit } from '../types'

import { formatFixed, formatNumber } from '@/utils/formatNumber'
import { celsiusToFahrenheit, kmToMiles, milesToKm } from '@/utils/units'

import {
  activityTypeIsRowing,
  activityTypeIsRunning,
  activityTypeIsStandUpPaddling,
  activityTypeIsSwimming,
  activityTypeIsWalking,
  activityTypeUsesKnots,
} from './activityType'

/** The user's unit system. */
export type Units = Schemas['Units']

/** Metres-per-second to kilometres-per-hour. */
const MS_TO_KMH = 3.6
/** Metres-per-second to miles-per-hour. */
const MS_TO_MPH = 2.23694
/** Metres-per-second to knots. */
const MS_TO_KNOTS = 1.94384
/** Metres in one mile. */
export const METERS_PER_MILE = 1609.34
/** Metres in one yard. */
export const METERS_PER_YARD = 0.9144
/** Metres to feet. */
const METERS_TO_FEET = 3.28084

/** A formatted metric split into its value and unit for the metric pills. */
export interface FormattedMetric {
  /** The formatted numeric value (no unit). */
  value: string
  /** The unit key, or `null` for a unitless value. */
  unit: UnitKey | null
}

/**
 * Formats a duration as `H:MM:SS` (or `MM:SS` under an hour).
 *
 * @param seconds - Duration in seconds.
 * @returns The clock-formatted duration, or `--` for missing input.
 */
export function formatHmsDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '--'
  }
  const whole = Math.floor(seconds)
  const hours = Math.floor(whole / 3600)
  const minutes = Math.floor((whole % 3600) / 60)
  const secs = whole % 60
  const mm = minutes.toString().padStart(2, '0')
  const ss = secs.toString().padStart(2, '0')
  if (hours > 0) {
    return `${hours}:${mm}:${ss}`
  }
  return `${mm}:${ss}`
}

/**
 * Formats `minutes:seconds` from a per-unit pace in seconds, rolling a rounded
 * 60 up to the next minute. Exported for chart tooltips/ticks that plot pace in
 * seconds and need a `M:SS` label.
 *
 * @param secondsPerUnit - Seconds for the pace's distance unit.
 * @returns The `M:SS` pace string.
 */
export function formatPaceClock(secondsPerUnit: number): string {
  let minutes = Math.floor(secondsPerUnit / 60)
  let seconds = Math.round(secondsPerUnit - minutes * 60)
  if (seconds === 60) {
    minutes += 1
    seconds = 0
  }
  return `${minutes}:${seconds.toString().padStart(2, '0')}`
}

/**
 * Resolves the pace unit key for an activity type and unit system.
 *
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The pace unit key (e.g. `minPerKm`).
 */
export function paceUnitLabel(activityType: ActivityType, units: Units): UnitKey {
  if (activityTypeIsSwimming(activityType)) {
    return units === 'imperial' ? 'minPer100yd' : 'minPer100m'
  }
  if (activityTypeIsRowing(activityType) || activityTypeIsStandUpPaddling(activityType)) {
    return 'minPer500m'
  }
  return units === 'imperial' ? 'minPerMi' : 'minPerKm'
}

/**
 * Converts a pace from seconds-per-metre into seconds for the activity's
 * display distance unit (km/mi for foot sports, 100m/100yd for swimming, 500m
 * for rowing/SUP).
 *
 * @param secondsPerMeter - Pace in seconds per metre.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns Seconds for the display distance unit.
 */
export function paceToDisplaySeconds(
  secondsPerMeter: number,
  activityType: ActivityType,
  units: Units,
): number {
  if (activityTypeIsSwimming(activityType)) {
    return units === 'imperial' ? secondsPerMeter * 100 * METERS_PER_YARD : secondsPerMeter * 100
  }
  if (activityTypeIsRowing(activityType) || activityTypeIsStandUpPaddling(activityType)) {
    return secondsPerMeter * 500
  }
  return units === 'imperial' ? secondsPerMeter * METERS_PER_MILE : secondsPerMeter * 1000
}

/**
 * Formats a pace from seconds-per-metre into the unit appropriate for the
 * activity type (running min/km·mi, swimming
 * min/100m·100yd, rowing/SUP min/500m).
 *
 * @param secondsPerMeter - Pace in seconds per metre.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The split pace metric.
 */
export function formatPace(
  secondsPerMeter: number | null | undefined,
  activityType: ActivityType,
  units: Units,
): FormattedMetric {
  const unit = paceUnitLabel(activityType, units)
  if (secondsPerMeter === null || secondsPerMeter === undefined || secondsPerMeter <= 0) {
    return { value: '--', unit }
  }
  return {
    value: formatPaceClock(paceToDisplaySeconds(secondsPerMeter, activityType, units)),
    unit,
  }
}

/**
 * Resolves the speed unit key, accounting for marine sports (knots).
 *
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The speed unit key.
 */
export function speedUnitLabel(activityType: ActivityType, units: Units): UnitKey {
  if (activityTypeUsesKnots(activityType)) {
    return 'kn'
  }
  return units === 'imperial' ? 'mph' : 'kmh'
}

/**
 * Converts a speed from metres-per-second into the display unit's numeric
 * value, using knots for marine sports and otherwise the user's unit system.
 *
 * @param metersPerSecond - Speed in metres per second.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The converted speed value.
 */
export function speedToDisplay(
  metersPerSecond: number,
  activityType: ActivityType,
  units: Units,
): number {
  if (activityTypeUsesKnots(activityType)) {
    return metersPerSecond * MS_TO_KNOTS
  }
  return metersPerSecond * (units === 'imperial' ? MS_TO_MPH : MS_TO_KMH)
}

/**
 * Formats a speed from metres-per-second, using knots for marine sports and
 * otherwise the user's unit system.
 *
 * @param metersPerSecond - Speed in metres per second.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The split speed metric.
 */
export function formatSpeed(
  metersPerSecond: number | null | undefined,
  activityType: ActivityType,
  units: Units,
): FormattedMetric {
  const unit = speedUnitLabel(activityType, units)
  if (metersPerSecond === null || metersPerSecond === undefined || metersPerSecond < 0) {
    return { value: '--', unit }
  }
  return { value: formatFixed(speedToDisplay(metersPerSecond, activityType, units), 2), unit }
}

/**
 * Resolves the distance unit key, accounting for swimming (metres/yards).
 *
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The distance unit key.
 */
export function distanceUnitLabel(activityType: ActivityType, units: Units): UnitKey {
  if (activityTypeIsSwimming(activityType)) {
    return units === 'imperial' ? 'yd' : 'm'
  }
  return units === 'imperial' ? 'mi' : 'km'
}

/**
 * Converts a distance into the unit {@link distanceUnitLabel} names for the activity.
 *
 * @param meters - Distance in metres.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The distance in metres/yards for swimming, kilometres/miles otherwise.
 */
export function distanceToDisplay(
  meters: number,
  activityType: ActivityType,
  units: Units,
): number {
  if (activityTypeIsSwimming(activityType)) {
    return units === 'imperial' ? meters / METERS_PER_YARD : meters
  }
  const km = meters / 1000
  return units === 'imperial' ? kmToMiles(km) : km
}

/**
 * Converts a distance entered in the unit {@link distanceUnitLabel} names for the activity back to metres.
 *
 * @param value - Distance in metres/yards for swimming, kilometres/miles otherwise.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The distance in metres.
 */
export function displayToDistanceMeters(
  value: number,
  activityType: ActivityType,
  units: Units,
): number {
  if (activityTypeIsSwimming(activityType)) {
    return units === 'imperial' ? value * METERS_PER_YARD : value
  }
  return (units === 'imperial' ? milesToKm(value) : value) * 1000
}

/**
 * Formats a distance from metres. Swimming is shown in metres/yards; other
 * sports in kilometres/miles.
 *
 * @param meters - Distance in metres.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The split distance metric.
 */
export function formatDistance(
  meters: number | null | undefined,
  activityType: ActivityType,
  units: Units,
): FormattedMetric {
  const unit = distanceUnitLabel(activityType, units)
  if (meters === null || meters === undefined || meters < 0) {
    return { value: '--', unit }
  }
  const value = distanceToDisplay(meters, activityType, units)
  return {
    value: activityTypeIsSwimming(activityType) ? formatNumber(value) : formatFixed(value, 2),
    unit,
  }
}

/**
 * Formats the length of a pool in the unit it is measured in, whatever units the viewer uses: a 25 yd pool is never a
 * 23 m one.
 *
 * @param meters - Pool length in metres.
 * @param unit - The unit the pool is measured in; metres when not recorded.
 * @returns The split pool length.
 */
export function formatPoolLength(meters: number, unit: PoolLengthUnit | null): FormattedMetric {
  const inYards = unit === 'yards'
  return {
    value: formatNumber(inYards ? meters / METERS_PER_YARD : meters, {
      minimumFractionDigits: 0,
      maximumFractionDigits: 2,
    }),
    unit: inYards ? 'yd' : 'm',
  }
}

/**
 * Converts metres to feet.
 *
 * @param meters - Elevation in metres.
 * @returns The equivalent feet.
 */
export function metersToFeet(meters: number): number {
  return meters * METERS_TO_FEET
}

/**
 * Converts an elevation from metres into the display unit's numeric value.
 *
 * @param meters - Elevation in metres.
 * @param units - The user's unit system.
 * @returns The converted elevation value.
 */
export function elevationToDisplay(meters: number, units: Units): number {
  return units === 'imperial' ? metersToFeet(meters) : meters
}

/**
 * Converts an elevation entered in the display unit back to metres.
 *
 * @param value - Elevation in metres or feet.
 * @param units - The user's unit system.
 * @returns The elevation in metres.
 */
export function displayToElevationMeters(value: number, units: Units): number {
  return units === 'imperial' ? value / METERS_TO_FEET : value
}

/**
 * Formats an elevation from metres into metres or feet.
 *
 * @param meters - Elevation in metres.
 * @param units - The user's unit system.
 * @returns The split elevation metric.
 */
export function formatElevation(meters: number | null | undefined, units: Units): FormattedMetric {
  const unit: UnitKey = units === 'imperial' ? 'ft' : 'm'
  if (meters === null || meters === undefined) {
    return { value: '--', unit }
  }
  return { value: formatNumber(elevationToDisplay(meters, units)), unit }
}

/**
 * Converts a temperature from Celsius into the display unit's numeric value.
 *
 * @param celsius - Temperature in Celsius.
 * @param units - The user's unit system.
 * @returns The converted temperature value.
 */
export function temperatureToDisplay(celsius: number, units: Units): number {
  return units === 'imperial' ? celsiusToFahrenheit(celsius) : celsius
}

/**
 * Resolves the cadence unit key: SPM on foot (running, walking, hiking,
 * snowshoeing), which the server stores in steps per minute; RPM otherwise.
 *
 * @param activityType - Numeric activity type.
 * @returns The cadence unit key.
 */
export function cadenceUnitLabel(activityType: ActivityType): UnitKey {
  return activityTypeIsRunning(activityType) || activityTypeIsWalking(activityType) ? 'spm' : 'rpm'
}
