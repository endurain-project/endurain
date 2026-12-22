import type { Activity, ActivityEditInput, ActivitySummary, ActivityType } from '../types'

import { isoToZonedWallClock, isValidTimeZone, zonedWallClockToIso } from '@/utils/datetime'
import { toNumberOrNull } from '@/utils/number'

import {
  displayToDistanceMeters,
  displayToElevationMeters,
  distanceToDisplay,
  elevationToDisplay,
  type Units,
} from './format'

/** The longest duration the server takes, in seconds: one week. */
const MAX_DURATION_SECONDS = 604_800

/** The decimals kept when a stored number is shown in an input. */
const INPUT_DECIMALS = 2

/**
 * Whether every source of an activity is an entry by hand, which is what lets its owner edit what a
 * recording would have measured. An activity whose sources are not known (anyone but the owner reads none)
 * is not one.
 *
 * @param activity - The activity, or the part of it that names its sources.
 * @returns `true` when the activity has sources and all of them are manual entries.
 */
export function isManualEntry(activity: Pick<Activity, 'sourceKinds'>): boolean {
  return activity.sourceKinds.length > 0 && activity.sourceKinds.every((kind) => kind === 'manual')
}

/**
 * The timezone an entry by hand is read in: the athlete's own, or the browser's when the profile has none.
 *
 * @param profileTimeZone - The IANA timezone of the athlete's profile, or `null` when unset.
 * @returns A timezone name the runtime knows.
 */
export function resolveEntryTimeZone(profileTimeZone: string | null | undefined): string {
  if (profileTimeZone && isValidTimeZone(profileTimeZone)) {
    return profileTimeZone
  }
  const browser = Intl.DateTimeFormat().resolvedOptions().timeZone
  return browser && isValidTimeZone(browser) ? browser : 'UTC'
}

/** The measured fields of an activity as the form edits them: every one a string, as the inputs hold it. */
export interface MeasuredFormValues {
  /** Start date, `yyyy-mm-dd`. */
  date: string
  /** Start time of day, `hh:mm`. */
  time: string
  hours: string
  minutes: string
  seconds: string
  /** Distance in the unit of the sport and the unit system. */
  distance: string
  /** Elevation gain in metres or feet. */
  elevation: string
  calories: string
}

/** Where a measured field can fail: the start (date and time), the duration, or one of the numbers. */
export type MeasuredErrorField = 'start' | 'duration' | 'distance' | 'elevation' | 'calories'

/** The failing measured fields, each as the message key to show. */
export type MeasuredErrors = Partial<Record<MeasuredErrorField, string>>

/** What reading the measured fields needs besides the strings. */
export interface MeasuredContext {
  activityType: ActivityType
  units: Units
  /** IANA timezone the start is a wall clock in. */
  timeZone: string
}

/** The measured fields read from the form, in what the server takes. */
export interface ParsedMeasured {
  /** ISO 8601 start with an offset. */
  startTime: string
  durationSeconds: number
  /** Metres, or `null` when the field is empty. */
  distance: number | null
  /** Metres, or `null` when the field is empty. */
  elevationGain: number | null
  /** Kilocalories, or `null` when the field is empty. */
  calories: number | null
}

/**
 * Writes a number into an input, without trailing noise from a unit conversion.
 *
 * @param value - The number.
 * @returns Its text, rounded to two decimals.
 */
function inputText(value: number): string {
  return String(Number(value.toFixed(INPUT_DECIMALS)))
}

/**
 * The measured fields of a new entry: starting now in the timezone, with no duration, distance, elevation or
 * calories.
 *
 * @param timeZone - IANA timezone the start is read in.
 * @param now - The instant that counts as now.
 * @returns The form values.
 */
export function emptyMeasuredValues(timeZone: string, now: Date = new Date()): MeasuredFormValues {
  const start = isoToZonedWallClock(now.toISOString(), timeZone)
  return {
    date: start?.date ?? '',
    time: start?.time ?? '',
    hours: '',
    minutes: '',
    seconds: '',
    distance: '',
    elevation: '',
    calories: '',
  }
}

/**
 * A stored distance as an input shows it: in the unit of the sport and the unit system; an empty input for zero.
 *
 * @param meters - The stored distance in metres.
 * @param activityType - The sport the distance is shown for.
 * @param units - The user's unit system.
 * @returns The input's text.
 */
export function distanceInputText(
  meters: number,
  activityType: ActivityType,
  units: Units,
): string {
  return meters > 0 ? inputText(distanceToDisplay(meters, activityType, units)) : ''
}

/**
 * The measured fields of an activity as the form shows them, in the user's units and the timezone the start is
 * read in. A value the activity does not have, or a distance of zero, is an empty input.
 *
 * @param activity - The activity entered by hand.
 * @param units - The user's unit system.
 * @param timeZone - IANA timezone the start is read in.
 * @returns The form values.
 */
export function measuredValuesFromActivity(
  activity: ActivitySummary,
  units: Units,
  timeZone: string,
): MeasuredFormValues {
  const start = activity.startTime ? isoToZonedWallClock(activity.startTime, timeZone) : null
  const duration = Math.round(activity.totalElapsedTime ?? activity.totalTimerTime ?? 0)
  return {
    date: start?.date ?? '',
    time: start?.time ?? '',
    hours: duration > 0 ? String(Math.floor(duration / 3600)) : '',
    minutes: duration > 0 ? String(Math.floor((duration % 3600) / 60)) : '',
    seconds: duration > 0 ? String(duration % 60) : '',
    distance: distanceInputText(activity.distance, activity.activityType, units),
    elevation:
      activity.elevationGain === null
        ? ''
        : inputText(elevationToDisplay(activity.elevationGain, units)),
    calories: activity.calories === null ? '' : String(activity.calories),
  }
}

/**
 * Re-expresses a typed distance when a change of sport changes its unit (metres or yards for a swim, kilometres or
 * miles for the rest), so the distance means the same thing before and after.
 *
 * @param text - The distance as typed.
 * @param from - The sport the text was typed for.
 * @param to - The sport now picked.
 * @param units - The user's unit system.
 * @returns The distance in the unit of the new sport; the text itself when it is empty, invalid or in the same unit.
 */
export function convertDistanceText(
  text: string,
  from: ActivityType,
  to: ActivityType,
  units: Units,
): string {
  const value = toNumberOrNull(text)
  if (value === null) {
    return text
  }
  const meters = displayToDistanceMeters(value, from, units)
  const converted = inputText(distanceToDisplay(meters, to, units))
  return converted === inputText(value) ? text : converted
}

/** An input read as a number: `value` is `null` for an empty input; the whole result is `null` for an invalid one. */
type Amount = { value: number | null } | null

/**
 * Reads a non-negative number out of an input that may be empty.
 *
 * @param text - The input's text.
 * @param whole - Whether only a whole number is valid.
 * @returns The amount, or `null` when the text is not a valid one.
 */
function readAmount(text: string, whole: boolean): Amount {
  if (text.trim() === '') {
    return { value: null }
  }
  const value = toNumberOrNull(text)
  if (value === null || value < 0 || (whole && !Number.isInteger(value))) {
    return null
  }
  return { value }
}

/**
 * Reads a rating (the perceived effort or the feeling) out of an input that may be empty.
 *
 * @param text - The input's text.
 * @param min - The lowest rating the server takes.
 * @param max - The highest rating the server takes.
 * @returns The rating (`null` for an empty input), or `null` itself when the text is not a whole number in range.
 */
export function parseRating(
  text: string,
  min: number,
  max: number,
): { value: number | null } | null {
  const amount = readAmount(text, true)
  return amount === null || (amount.value !== null && (amount.value < min || amount.value > max))
    ? null
    : amount
}

/** The lowest and highest perceived effort the server takes. */
export const RPE_RANGE = { min: 10, max: 100 } as const
/** The lowest and highest feeling the server takes. */
export const FEELING_RANGE = { min: 0, max: 100 } as const

/**
 * Reads the perceived effort out of an input that may be empty.
 *
 * @param text - The input's text.
 * @returns The effort (`null` for an empty input), or `null` itself when the text is not a whole number in range.
 */
export function parseRpe(text: string): { value: number | null } | null {
  return parseRating(text, RPE_RANGE.min, RPE_RANGE.max)
}

/**
 * Reads the feeling out of an input that may be empty.
 *
 * @param text - The input's text.
 * @returns The feeling (`null` for an empty input), or `null` itself when the text is not a whole number in range.
 */
export function parseFeeling(text: string): { value: number | null } | null {
  return parseRating(text, FEELING_RANGE.min, FEELING_RANGE.max)
}

/**
 * Reads the measured fields of the form into what the server takes, or says which fields fail.
 *
 * @param values - The form values.
 * @param context - The sport, unit system and timezone the values are read in.
 * @returns The parsed values (`null` when any field fails) and the message key of each failing field.
 */
export function parseMeasured(
  values: MeasuredFormValues,
  context: MeasuredContext,
): { parsed: ParsedMeasured | null; errors: MeasuredErrors } {
  const errors: MeasuredErrors = {}

  let startTime: string | null = null
  if (values.date === '' || values.time === '') {
    errors.start = 'activities.measured.error.startRequired'
  } else {
    startTime = zonedWallClockToIso(values.date, values.time, context.timeZone)
    if (startTime === null) {
      errors.start = 'activities.measured.error.startInvalid'
    }
  }

  const hours = readAmount(values.hours, true)
  const minutes = readAmount(values.minutes, true)
  const seconds = readAmount(values.seconds, true)
  let durationSeconds = 0
  if (hours === null || minutes === null || seconds === null) {
    errors.duration = 'activities.measured.error.durationInvalid'
  } else {
    durationSeconds = (hours.value ?? 0) * 3600 + (minutes.value ?? 0) * 60 + (seconds.value ?? 0)
    if (durationSeconds < 1) {
      errors.duration = 'activities.measured.error.durationRequired'
    } else if (durationSeconds > MAX_DURATION_SECONDS) {
      errors.duration = 'activities.measured.error.durationTooLong'
    }
  }

  const distance = readAmount(values.distance, false)
  if (distance === null) {
    errors.distance = 'activities.measured.error.distanceInvalid'
  }
  const elevation = readAmount(values.elevation, false)
  if (elevation === null) {
    errors.elevation = 'activities.measured.error.elevationInvalid'
  }
  const calories = readAmount(values.calories, true)
  if (calories === null) {
    errors.calories = 'activities.measured.error.caloriesInvalid'
  }

  if (
    startTime === null ||
    distance === null ||
    elevation === null ||
    calories === null ||
    Object.keys(errors).length > 0
  ) {
    return { parsed: null, errors }
  }
  return {
    parsed: {
      startTime,
      durationSeconds,
      distance:
        distance.value === null
          ? null
          : Math.round(
              displayToDistanceMeters(distance.value, context.activityType, context.units),
            ),
      elevationGain:
        elevation.value === null
          ? null
          : Math.round(displayToElevationMeters(elevation.value, context.units)),
      calories: calories.value,
    },
    errors,
  }
}

/** The measured members of an edit. */
export type MeasuredEdit = Pick<
  ActivityEditInput,
  'distance' | 'startTime' | 'durationSeconds' | 'elevationGain' | 'calories'
>

/**
 * Picks the measured fields the athlete changed since the form was filled. An untouched field is left out, so the
 * rounded text it was shown as never overwrites the stored value, and a field the server refuses to clear
 * (elevation, calories) cannot be emptied.
 *
 * @param values - The form values now.
 * @param seeded - The form values the activity filled it with.
 * @param parsed - The values now, read by {@link parseMeasured}.
 * @param storedStart - The seconds of the stored start and the timezone it is read in, kept when only the date changed.
 * @returns The members to send, and the message key of each field that cannot be cleared.
 */
export function measuredChanges(
  values: MeasuredFormValues,
  seeded: MeasuredFormValues,
  parsed: ParsedMeasured,
  storedStart?: { seconds: number; timeZone: string },
): { changes: MeasuredEdit; errors: MeasuredErrors } {
  const changes: MeasuredEdit = {}
  const errors: MeasuredErrors = {}
  if (values.date !== seeded.date || values.time !== seeded.time) {
    // The time input has minute precision: a date-only change keeps the seconds the start was stored with.
    const keepSeconds =
      storedStart !== undefined && values.time === seeded.time
        ? zonedWallClockToIso(
            values.date,
            `${values.time}:${String(storedStart.seconds).padStart(2, '0')}`,
            storedStart.timeZone,
          )
        : null
    changes.startTime = keepSeconds ?? parsed.startTime
  }
  if (
    values.hours !== seeded.hours ||
    values.minutes !== seeded.minutes ||
    values.seconds !== seeded.seconds
  ) {
    changes.durationSeconds = parsed.durationSeconds
  }
  if (values.distance !== seeded.distance) {
    changes.distance = parsed.distance ?? 0
  }
  if (values.elevation !== seeded.elevation) {
    if (parsed.elevationGain === null) {
      errors.elevation = 'activities.measured.error.cannotClear'
    } else {
      changes.elevationGain = parsed.elevationGain
    }
  }
  if (values.calories !== seeded.calories) {
    if (parsed.calories === null) {
      errors.calories = 'activities.measured.error.cannotClear'
    } else {
      changes.calories = parsed.calories
    }
  }
  return { changes, errors }
}
