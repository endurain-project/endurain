/**
 * Formatters for aggregate summary metrics. Unlike the activities formatters
 * (which are pace/sport-aware), summary totals are plain rollups, so distance is
 * always shown in km/mi (`formatTotalDistance`) and duration as a compact `Hh Mm` clock. Each returns a
 * `{ value, unit }` split so callers can render the unit in a muted style.
 */

import type { Units } from '@/features/activities/utils/format'
import type { UnitKey } from '@/i18n'

import { formatNumber } from '@/utils/formatNumber'

/** A formatted summary metric split into its value and unit. */
export interface SummaryMetric {
  /** The formatted numeric value (no unit). */
  value: string
  /** The unit key, or `null` for a unitless value. */
  unit: UnitKey | null
}

/** Metres to feet, for imperial elevation. */
const METERS_TO_FEET = 3.28084

/**
 * Formats an aggregate elevation gain in metres (metric) or feet (imperial),
 * rounded to a whole number.
 *
 * @param meters - Total elevation gain in metres.
 * @param units - The user's unit system.
 * @returns The formatted elevation and its unit.
 */
export function formatSummaryElevation(meters: number, units: Units): SummaryMetric {
  const value = units === 'imperial' ? meters * METERS_TO_FEET : meters
  return { value: formatNumber(value), unit: units === 'imperial' ? 'ft' : 'm' }
}

/**
 * Formats an aggregate duration as a compact `Hh Mm` clock (`Mm` under an hour),
 * suited to large rollups that can span hundreds of hours. Returns the parts so the
 * view can render them with the localized duration format.
 *
 * @param seconds - Total duration in seconds.
 * @returns The whole hours and the remaining whole minutes.
 */
export function formatSummaryDuration(seconds: number): { hours: number; minutes: number } {
  const whole = Math.max(0, Math.floor(seconds))
  return { hours: Math.floor(whole / 3600), minutes: Math.floor((whole % 3600) / 60) }
}

/**
 * Formats an aggregate calorie total, rounded and grouped into thousands in the
 * app language.
 *
 * @param calories - Total calories.
 * @returns The formatted calorie total and its unit.
 */
export function formatSummaryCalories(calories: number): SummaryMetric {
  return { value: formatNumber(calories), unit: 'kcal' }
}
