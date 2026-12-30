import type { MetricPillVariants } from '@/components/ui/metric-pill'
import type { UnitKey } from '@/i18n'

import type { ActivitySummary, ActivityType, CaloriesMethod } from '../types'
import {
  activityTypeIsCycling,
  activityTypeIsDistanceBased,
  activityTypeIsJumpRope,
  activityTypeIsOnWater,
  activityTypeIsRunning,
  activityTypeUsesPace,
} from './activityType'
import {
  formatDistance,
  formatElevation,
  formatHmsDuration,
  formatPace,
  formatPoolLength,
  formatSpeed,
  type FormattedMetric,
  type Units,
} from './format'
import { averageSwolf } from './swim'
import { formatNumber } from '@/utils/formatNumber'

/** Which privacy-gated metrics the current viewer is allowed to see. */
export interface MetricVisibility {
  pace: boolean
  speed: boolean
  hr: boolean
  power: boolean
  cadence: boolean
  elevation: boolean
}

/** A single summary metric tile. */
export interface MetricTile {
  /** Stable key for list rendering. */
  key: string
  /** i18n label key. */
  labelKey: string
  /** Formatted value. */
  value: string
  /** Unit key, or `null` for a unitless value. */
  unit: UnitKey | null
  /** Semantic colour accent for the value. */
  accent: NonNullable<MetricPillVariants['accent']>
  /** i18n key of a short note under the value, e.g. how an estimate was made. */
  hintKey?: string
  /** The length the note names, as its `length` placeholder. */
  hintLength?: FormattedMetric
}

/** The note naming how each kind of calorie estimate was made. */
const CALORIES_ESTIMATE_HINT_KEYS: Record<Exclude<CaloriesMethod, 'recorded'>, string> = {
  power: 'activities.metrics.caloriesFromPower',
  heart_rate: 'activities.metrics.caloriesFromHeartRate',
  met: 'activities.metrics.caloriesFromActivity',
}

/**
 * Formats an activity's calories, prefixed with "≈" when Endurain estimated them.
 *
 * @param calories - The calories in kcal.
 * @param method - Where the calories came from, or `null` when unknown.
 * @returns The formatted value.
 */
export function formatCalories(calories: number, method: CaloriesMethod | null): string {
  const value = formatNumber(calories)
  return method === null || method === 'recorded' ? value : `≈ ${value}`
}

/** Whether a numeric metric is present and finite. */
function has(value: number | null | undefined): value is number {
  return value !== null && value !== undefined && Number.isFinite(value)
}

/**
 * The activity's headline duration: moving (timer) time, matching the source app
 * and the activity list, or elapsed time when the timer time is missing or 0
 * (some imports and manual entries record no timer time).
 *
 * @param activity - The activity domain model.
 * @returns The duration in seconds, or `null` when neither time is positive.
 */
export function activityDuration(activity: ActivitySummary): number | null {
  for (const seconds of [activity.totalTimerTime, activity.totalElapsedTime]) {
    if (has(seconds) && seconds > 0) {
      return seconds
    }
  }
  return null
}

/**
 * The activity's elapsed (wall-clock) time when it differs from
 * {@link activityDuration}, e.g. a ride with long stops.
 *
 * @param activity - The activity domain model.
 * @returns The elapsed time in seconds, or `null` when absent or equal to the duration.
 */
export function distinctElapsedTime(activity: ActivitySummary): number | null {
  const elapsed = activity.totalElapsedTime
  const duration = activityDuration(activity)
  if (
    !has(elapsed) ||
    elapsed <= 0 ||
    duration === null ||
    Math.round(elapsed) === Math.round(duration)
  ) {
    return null
  }
  return elapsed
}

/** The most tiles a summary holds, two full rows of three. */
const MAX_SUMMARY_TILES = 6

/**
 * Builds the curated summary metric tiles for an activity: at most
 * six type-specific stats for distance-based activities, where heart rate takes
 * the room the others leave, and just calories/time/avg-HR for non-distance
 * sessions (gym/strength/racquet). Privacy-hidden stats are omitted for the
 * current viewer.
 *
 * @param activity - The activity domain model.
 * @param units - The user's unit system.
 * @param visibility - Which privacy-gated metrics the viewer may see.
 * @returns The ordered tiles to render (≤ 6 for distance activities, up to 5 otherwise).
 */
export function buildActivityMetrics(
  activity: ActivitySummary,
  units: Units,
  visibility: MetricVisibility,
): MetricTile[] {
  const type = activity.activityType
  const tiles: MetricTile[] = []

  const pushTime = (): void => {
    const duration = activityDuration(activity)
    if (duration !== null) {
      tiles.push({
        key: 'time',
        labelKey: 'activities.metrics.time',
        value: formatHmsDuration(duration),
        unit: null,
        accent: 'ink',
      })
    }
  }
  // Distance sessions show a distinct elapsed time on their pace/speed charts;
  // non-distance sessions have no such chart, so it gets a tile of its own.
  const pushElapsed = (): void => {
    const elapsed = distinctElapsedTime(activity)
    if (elapsed !== null) {
      tiles.push({
        key: 'elapsedTime',
        labelKey: 'activities.metrics.elapsedTime',
        value: formatHmsDuration(elapsed),
        unit: null,
        accent: 'ink',
      })
    }
  }
  const pushCalories = (): void => {
    if (has(activity.calories)) {
      tiles.push({
        key: 'calories',
        labelKey: 'activities.metrics.calories',
        value: formatCalories(activity.calories, activity.caloriesMethod),
        unit: 'kcal',
        accent: 'effort',
        hintKey:
          activity.caloriesMethod === null || activity.caloriesMethod === 'recorded'
            ? undefined
            : CALORIES_ESTIMATE_HINT_KEYS[activity.caloriesMethod],
      })
    }
  }
  const pushPace = (): void => {
    if (visibility.pace && has(activity.pace)) {
      const pace = formatPace(activity.pace, type, units)
      tiles.push({
        key: 'pace',
        labelKey: 'activities.metrics.avgPace',
        value: pace.value,
        unit: pace.unit,
        accent: 'info',
      })
    }
  }
  const pushAvgSpeed = (): void => {
    if (visibility.speed && has(activity.averageSpeed)) {
      const speed = formatSpeed(activity.averageSpeed, type, units)
      tiles.push({
        key: 'avgSpeed',
        labelKey: 'activities.metrics.avgSpeed',
        value: speed.value,
        unit: speed.unit,
        accent: 'info',
      })
    }
  }
  const pushElevationGain = (): void => {
    if (visibility.elevation && has(activity.elevationGain)) {
      const gain = formatElevation(activity.elevationGain, units)
      tiles.push({
        key: 'elevationGain',
        labelKey: 'activities.metrics.elevationGain',
        value: gain.value,
        unit: gain.unit,
        accent: 'goal',
      })
    }
  }
  const pushAvgPower = (): void => {
    if (visibility.power && has(activity.averagePower)) {
      tiles.push({
        key: 'avgPower',
        labelKey: 'activities.metrics.avgPower',
        value: formatNumber(activity.averagePower),
        unit: 'w',
        accent: 'effort',
      })
    }
  }
  // A SWOLF compares only between pools of the same length, so its tile names the pool's. It gives
  // away the time and the strokes it adds up, so it needs both to be visible.
  const pushSwolf = (): void => {
    const swolf = averageSwolf(activity)
    if (visibility.pace && visibility.speed && visibility.cadence && swolf !== null) {
      tiles.push({
        key: 'swolf',
        labelKey: 'activities.metrics.swolf',
        value: formatNumber(swolf),
        unit: null,
        accent: 'goal',
        ...(has(activity.poolLength) && {
          hintKey: 'activities.metrics.poolLength',
          hintLength: formatPoolLength(activity.poolLength, activity.poolLengthUnit),
        }),
      })
    }
  }
  const pushAvgHr = (): void => {
    if (visibility.hr && has(activity.averageHr)) {
      tiles.push({
        key: 'avgHr',
        labelKey: 'activities.metrics.avgHr',
        value: formatNumber(activity.averageHr),
        unit: 'bpm',
        accent: 'hr',
      })
    }
  }
  const pushMaxHr = (): void => {
    if (visibility.hr && has(activity.maxHr)) {
      tiles.push({
        key: 'maxHr',
        labelKey: 'activities.metrics.maxHr',
        value: formatNumber(activity.maxHr),
        unit: 'bpm',
        accent: 'hr',
      })
    }
  }
  // Average, then maximum heart rate, as far as there is room beside the calories.
  const pushHrWithinLimit = (): void => {
    const limit = has(activity.calories) ? MAX_SUMMARY_TILES - 1 : MAX_SUMMARY_TILES
    for (const pushHr of [pushAvgHr, pushMaxHr]) {
      if (tiles.length < limit) {
        pushHr()
      }
    }
  }
  // Jump rope: total_cycles is the total jump count and the headline metric
  // (jump rope has no distance). Other sports interpret cycles differently
  // (strides/pedal revolutions/strokes) where cadence already covers it.
  const pushJumps = (): void => {
    if (activityTypeIsJumpRope(type) && has(activity.totalCycles)) {
      tiles.push({
        key: 'jumps',
        labelKey: 'activities.metrics.jumps',
        value: formatNumber(activity.totalCycles),
        unit: null,
        accent: 'brand',
      })
    }
  }

  // Non-distance sessions (gym/strength/yoga/racquet/…): calories, time, avg HR.
  if (!activityTypeIsDistanceBased(type)) {
    pushJumps()
    pushCalories()
    pushTime()
    pushElapsed()
    pushAvgHr()
    return tiles
  }

  // Distance-based: up to six type-curated stats, starting with distance + time.
  const distance = formatDistance(activity.distance, type, units)
  tiles.push({
    key: 'distance',
    labelKey: 'activities.metrics.distance',
    value: distance.value,
    unit: distance.unit,
    accent: 'brand',
  })
  pushTime()

  if (activityTypeIsCycling(type)) {
    // distance, time, elevation gain, avg power, avg speed, HR if there is room, calories
    pushElevationGain()
    pushAvgPower()
    pushAvgSpeed()
    pushHrWithinLimit()
    pushCalories()
  } else if (activityTypeIsRunning(type)) {
    // distance, time, pace, avg power, elevation gain, HR if there is room, calories
    pushPace()
    pushAvgPower()
    pushElevationGain()
    pushHrWithinLimit()
    pushCalories()
  } else {
    // walking/swimming/skiing/sailing/…: distance, time, pace or speed (as in the
    // activity list), SWOLF of a pool swim, elevation gain unless on water, HR if there is room, calories
    if (activityTypeUsesPace(type)) {
      pushPace()
    } else {
      pushAvgSpeed()
    }
    if (!activityTypeIsOnWater(type)) {
      pushElevationGain()
    }
    pushSwolf()
    pushHrWithinLimit()
    pushCalories()
  }

  return tiles
}

/**
 * Formats a single lap's pace or speed for the laps table, choosing pace vs.
 * speed by activity type.
 *
 * @param enhancedAvgPace - Lap average pace in seconds per metre.
 * @param enhancedAvgSpeed - Lap average speed in metres per second.
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The split pace or speed metric, or `null` when the lap has no reading.
 */
export function formatLapTempo(
  enhancedAvgPace: number | null,
  enhancedAvgSpeed: number | null,
  activityType: ActivityType,
  units: Units,
): FormattedMetric | null {
  if (activityTypeUsesPace(activityType)) {
    return enhancedAvgPace === null ? null : formatPace(enhancedAvgPace, activityType, units)
  }
  return enhancedAvgSpeed === null ? null : formatSpeed(enhancedAvgSpeed, activityType, units)
}
