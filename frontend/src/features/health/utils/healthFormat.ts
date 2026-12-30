/**
 * Health display formatters — pure functions that turn raw metric values into
 * the strings shown on the dashboard cards. Unit-system-aware values (weight,
 * water) convert via the shared `@/utils/units` helpers; formatters that print a
 * unit symbol or a duration take the resolver from `useUnitFormat()` so the text
 * comes from the active locale; threshold logic (BMI category, HRV status)
 * returns i18n key suffixes the view resolves to labels, keeping the cutoffs
 * unit-testable and out of the template.
 */

import type { UnitKey } from '@/i18n'
import type { Schemas } from '@/types'
import type { FastingSnapshot, HealthChartBucket } from '@/features/health/types'

import { secondsToHoursMinutes, todayIsoDate } from '@/utils/datetime'
import { formatFixed, formatNumber } from '@/utils/formatNumber'
import { celsiusToFahrenheit, kgToLbs, mlToFlOz } from '@/utils/units'

type Units = Schemas['Units']

/** Resolves a unit key to its localized symbol (`useUnitFormat().unitLabel`). */
type UnitLabel = (unit: UnitKey) => string

/** Formats an hours-and-minutes duration (`useUnitFormat().duration`). */
type DurationFormat = (hours: number, minutes: number, showZeroHours?: boolean) => string

/**
 * Formats a duration in seconds as a compact localized hours-and-minutes string
 * (e.g. `8h 5m`), always showing the hours part (`0h 5m`).
 *
 * @param seconds - Duration in seconds (clamped to zero if negative).
 * @param duration - The localized hours-and-minutes formatter.
 * @returns The hours-and-minutes representation.
 */
export function formatHoursMinutes(seconds: number, duration: DurationFormat): string {
  const { hours, minutes } = secondsToHoursMinutes(seconds)
  return duration(hours, minutes, true)
}

/**
 * Formats a duration in seconds as a zero-padded `HH:MM:SS` clock, used by the
 * live fasting timer where the seconds tick is meaningful.
 *
 * @param seconds - Elapsed duration in seconds (clamped to zero if negative).
 * @returns The `HH:MM:SS` representation.
 */
export function formatElapsedClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const secs = total % 60
  const pad = (value: number): string => String(value).padStart(2, '0')
  return `${pad(hours)}:${pad(minutes)}:${pad(secs)}`
}

/**
 * Formats a resting heart rate as `52 bpm`.
 *
 * @param bpm - Resting heart rate in beats per minute.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted heart rate.
 */
export function formatRestingHeartRate(bpm: number, unitLabel: UnitLabel): string {
  return `${formatNumber(bpm)} ${unitLabel('bpm')}`
}

/**
 * Formats a heart rate variability in milliseconds, with the decimal its source gives, if any.
 *
 * @param ms - The heart rate variability in milliseconds.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted heart rate variability (e.g. `48.5 ms`).
 */
export function formatHrv(ms: number, unitLabel: UnitLabel): string {
  return `${formatNumber(ms, { minimumFractionDigits: 0, maximumFractionDigits: 1 })} ${unitLabel('ms')}`
}

/**
 * Formats a skin-temperature deviation to one decimal place. A deviation is a
 * temperature difference, so the Fahrenheit value scales by 9/5 with no offset.
 *
 * @param celsius - Deviation in degrees Celsius (may be negative).
 * @param units - The unit system the user reads temperatures in.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted deviation (`-1.2 °C`, `+0.4 °C` or `-2.2 °F`; positive values carry a `+`).
 */
export function formatSkinTempDeviation(
  celsius: number,
  units: Units,
  unitLabel: UnitLabel,
): string {
  const imperial = units === 'imperial'
  const value = imperial ? (celsius * 9) / 5 : celsius
  const sign = Math.round(value * 10) > 0 ? '+' : ''
  return `${sign}${formatFixed(value, 1)} ${unitLabel(imperial ? 'fahrenheit' : 'celsius')}`
}

/**
 * Formats a skin temperature to one decimal place.
 *
 * @param celsius - Temperature in degrees Celsius.
 * @param units - The unit system the user reads temperatures in.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted temperature (`34.2 °C` or `93.6 °F`).
 */
export function formatSkinTemp(celsius: number, units: Units, unitLabel: UnitLabel): string {
  return units === 'imperial'
    ? `${formatFixed(celsiusToFahrenheit(celsius), 1)} ${unitLabel('fahrenheit')}`
    : `${formatFixed(celsius, 1)} ${unitLabel('celsius')}`
}

/**
 * Formats a weight as a value and its unit, converting to pounds when the user weighs in imperial.
 *
 * @param weightKg - Weight in kilograms.
 * @param weightUnits - The unit system the user weighs in.
 * @returns The value to one decimal place, and `kg` or `lb`.
 */
export function splitWeight(
  weightKg: number,
  weightUnits: Units,
): { value: string; unit: UnitKey } {
  return weightUnits === 'imperial'
    ? { value: formatFixed(kgToLbs(weightKg), 1), unit: 'lb' }
    : { value: formatFixed(weightKg, 1), unit: 'kg' }
}

/**
 * Formats a weight, converting to pounds when the user weighs in imperial.
 *
 * @param weightKg - Weight in kilograms.
 * @param weightUnits - The unit system the user weighs in.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted weight (`72.0 kg` or `158.7 lb`).
 */
export function formatWeight(weightKg: number, weightUnits: Units, unitLabel: UnitLabel): string {
  const { value, unit } = splitWeight(weightKg, weightUnits)
  return `${value} ${unitLabel(unit)}`
}

/**
 * Formats a mass (bone/muscle), converting to pounds when the user weighs in
 * imperial, to two decimal places.
 *
 * @param massKg - Mass in kilograms.
 * @param weightUnits - The unit system the user weighs in.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted mass (`5.20 kg` or `11.46 lb`).
 */
export function formatBodyMass(massKg: number, weightUnits: Units, unitLabel: UnitLabel): string {
  if (weightUnits === 'imperial') {
    return `${formatFixed(kgToLbs(massKg), 2)} ${unitLabel('lb')}`
  }
  return `${formatFixed(massKg, 2)} ${unitLabel('kg')}`
}

/**
 * Formats the first day of a chart bucket for an axis label: the month and year for a monthly
 * bucket (e.g. `Jun 2026`), the full date otherwise (a week is labelled by its Monday).
 *
 * @param date - The bucket's first day as `yyyy-mm-dd`.
 * @param bucket - The span the bucket aggregates.
 * @param locale - BCP-47 locale tag controlling the output language.
 * @param formatDate - Writes a full date in the user's format, given its time zone.
 * @returns The label, or an empty string when `date` is unparseable.
 */
export function formatHealthChartLabel(
  date: string,
  bucket: HealthChartBucket,
  locale: string,
  formatDate: (date: string, timeZone: string) => string,
): string {
  if (bucket !== 'month') return formatDate(date, 'UTC')
  const [year, month] = date.split('-').map(Number)
  if (!year || !month) return ''
  return new Intl.DateTimeFormat(locale, { month: 'short', year: 'numeric' }).format(
    new Date(year, month - 1, 1),
  )
}

/**
 * Formats a Body Mass Index to one decimal place.
 *
 * @param bmi - The BMI value.
 * @returns The formatted BMI.
 */
export function formatBmi(bmi: number): string {
  return formatFixed(bmi, 1)
}

/**
 * Formats a step count with the app language's thousands separators.
 *
 * @param steps - The step count.
 * @returns The formatted step count.
 */
export function formatSteps(steps: number): string {
  return formatNumber(steps)
}

/**
 * Formats a water volume as a value and its unit, converting to US fluid ounces for imperial users.
 *
 * @param amountMl - Volume in millilitres.
 * @param units - The user's unit system.
 * @returns The value, and `ml` or `flOz`.
 */
export function splitWater(amountMl: number, units: Units): { value: string; unit: UnitKey } {
  return units === 'imperial'
    ? { value: formatFixed(mlToFlOz(amountMl), 1), unit: 'flOz' }
    : { value: formatNumber(amountMl), unit: 'ml' }
}

/**
 * Formats a water volume, converting to US fluid ounces for imperial users.
 *
 * @param amountMl - Volume in millilitres.
 * @param units - The user's unit system.
 * @param unitLabel - The unit symbol resolver.
 * @returns The formatted volume (`1500 ml` or `50.7 fl oz`).
 */
export function formatWater(amountMl: number, units: Units, unitLabel: UnitLabel): string {
  const { value, unit } = splitWater(amountMl, units)
  return `${value} ${unitLabel(unit)}`
}

/**
 * Resolves the i18n key suffix for a BMI category (WHO classification).
 *
 * @param bmi - The BMI value.
 * @returns The category key suffix (e.g. `bmiNormalWeight`).
 */
export function bmiCategoryKey(bmi: number): string {
  if (bmi < 18.5) return 'bmiUnderweight'
  if (bmi < 25) return 'bmiNormalWeight'
  if (bmi < 30) return 'bmiOverweight'
  if (bmi < 35) return 'bmiObesityClass1'
  if (bmi < 40) return 'bmiObesityClass2'
  return 'bmiObesityClass3'
}

/**
 * Maps an HRV status string to its i18n key suffix, or `null` when the status
 * is unrecognised.
 *
 * @param status - The backend HRV status (case-insensitive).
 * @returns The key suffix (e.g. `hrvBalanced`), or `null`.
 */
export function hrvStatusKey(status: string): string | null {
  switch (status.toUpperCase()) {
    case 'BALANCED':
      return 'hrvBalanced'
    case 'UNBALANCED':
      return 'hrvUnbalanced'
    case 'LOW':
      return 'hrvLow'
    case 'POOR':
      return 'hrvPoor'
    default:
      return null
  }
}

/**
 * Maps a sleep sub-score string to its i18n key suffix, or `null` when the
 * score is unrecognised. Shared by the overall score and every sub-score
 * (duration, quality, stage percentages, awake count).
 *
 * @param score - The backend sleep score (case-insensitive).
 * @returns The key suffix (e.g. `scoreExcellent`), or `null`.
 */
export function sleepScoreKey(score: string): string | null {
  switch (score.toUpperCase()) {
    case 'EXCELLENT':
      return 'scoreExcellent'
    case 'GOOD':
      return 'scoreGood'
    case 'FAIR':
      return 'scoreFair'
    case 'POOR':
      return 'scorePoor'
    default:
      return null
  }
}

/**
 * Seconds elapsed in a fasting session: computed live from the start time while
 * the fast is ongoing, otherwise the recorded duration.
 *
 * @param fasting - The fasting snapshot.
 * @param now - Current epoch milliseconds (injectable for testing).
 * @returns The elapsed seconds (never negative).
 */
export function fastingElapsedSeconds(fasting: FastingSnapshot, now: number = Date.now()): number {
  if (fasting.status === 'in_progress') {
    const start = new Date(fasting.startTime).getTime()
    return Math.max(0, Math.floor((now - start) / 1000))
  }
  return fasting.actualDurationSeconds ?? 0
}

/**
 * Current local time as a `yyyy-mm-ddTHH:mm` value for `<input type="datetime-local">`.
 *
 * The input element speaks local wall clock, so the UTC offset is subtracted
 * before slicing the ISO string.
 *
 * @returns The current local wall clock in `datetime-local` form.
 */
export function nowDateTimeLocalInput(): string {
  const now = new Date()
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

/**
 * Last minute of the viewer's local day as a `yyyy-mm-ddTHH:mm` value, for the `max` of an
 * `<input type="datetime-local">` so a future day cannot be picked.
 *
 * @returns Today's local date at 23:59 in `datetime-local` form.
 */
export function todayDateTimeLocalMax(): string {
  return `${todayIsoDate()}T23:59`
}

/**
 * Converts a stored UTC instant to the `datetime-local` value for the viewer.
 *
 * @param value - ISO 8601 instant from the API.
 * @returns The local wall clock in `datetime-local` form, or `''` when unparseable.
 */
export function toDateTimeLocalInput(value: string | null): string {
  if (!value) {
    return ''
  }
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return ''
  }
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

/**
 * Converts a `datetime-local` value back to an unambiguous UTC ISO instant.
 *
 * `<input type="datetime-local">` yields an offset-less string; sending it as-is
 * makes the backend read the viewer's wall clock as if it were UTC, storing an
 * instant that is wrong by their offset. `new Date(local)` parses the
 * offset-less form as local time (per spec), which is exactly what is wanted.
 *
 * @param local - The `yyyy-mm-ddTHH:mm` input value.
 * @returns A UTC ISO string, or `null` when empty/unparseable.
 */
export function dateTimeLocalToIso(local: string): string | null {
  if (!local) {
    return null
  }
  const ms = new Date(local).getTime()
  return Number.isNaN(ms) ? null : new Date(ms).toISOString()
}

/**
 * Converts a `datetime-local` value a form requires back to a UTC ISO instant,
 * read as local time like {@link dateTimeLocalToIso}.
 *
 * @param local - The `yyyy-mm-ddTHH:mm` input value, already validated as present.
 * @returns A UTC ISO string.
 * @throws {RangeError} When the value is not a date-time.
 */
export function requiredDateTimeLocalToIso(local: string): string {
  return new Date(local).toISOString()
}

/**
 * The viewer's local calendar day (`yyyy-mm-dd`) for a stored UTC instant.
 *
 * Slicing the ISO string yields the **UTC** day, which puts a late-evening entry
 * in an eastern timezone on tomorrow and an early-morning one in a western
 * timezone on yesterday. Used for grouping entries into daily buckets.
 *
 * @param iso - ISO 8601 instant from the API.
 * @returns The local `yyyy-mm-dd`, or `null` when unparseable.
 */
export function localDayOf(iso: string | null): string | null {
  if (!iso) {
    return null
  }
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return null
  }
  const year = date.getFullYear()
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}
