import type {
  ActivityType,
  BestEffort,
  RecordEffort,
  RecordSport,
  RecordType,
  ThumbnailPosition,
} from '../types'

import { formatZonedDateTime } from '@/utils/datetime'
import { formatNumber } from '@/utils/formatNumber'

import { activityTypeUsesPace } from './activityType'
import {
  distanceToDisplay,
  distanceUnitLabel,
  elevationToDisplay,
  formatDistance,
  formatElevation,
  formatHmsDuration,
  formatPace,
  formatSpeed,
  type FormattedMetric,
  type Units,
} from './format'

/** What a record ranks. */
export type RecordKind = 'fastestDistance' | 'bestPower' | 'longestDistance' | 'mostElevation'

/** The sports that have records, in the order they are offered. */
export const RECORD_SPORTS: readonly RecordSport[] = ['run', 'bike', 'swim']

/** The activity type whose units the values of each sport are shown in. */
const SPORT_ACTIVITY_TYPES: Record<RecordSport, ActivityType> = {
  run: 'run',
  bike: 'ride',
  swim: 'lap_swimming',
}

/** The sport of each record and what it ranks. */
const RECORDS: Record<RecordType, { sport: RecordSport; kind: RecordKind }> = {
  run_400m: { sport: 'run', kind: 'fastestDistance' },
  run_1k: { sport: 'run', kind: 'fastestDistance' },
  run_1mile: { sport: 'run', kind: 'fastestDistance' },
  run_5k: { sport: 'run', kind: 'fastestDistance' },
  run_10k: { sport: 'run', kind: 'fastestDistance' },
  run_15k: { sport: 'run', kind: 'fastestDistance' },
  run_10mile: { sport: 'run', kind: 'fastestDistance' },
  run_half_marathon: { sport: 'run', kind: 'fastestDistance' },
  run_30k: { sport: 'run', kind: 'fastestDistance' },
  run_marathon: { sport: 'run', kind: 'fastestDistance' },
  run_50k: { sport: 'run', kind: 'fastestDistance' },
  run_longest: { sport: 'run', kind: 'longestDistance' },
  bike_10k: { sport: 'bike', kind: 'fastestDistance' },
  bike_20k: { sport: 'bike', kind: 'fastestDistance' },
  bike_40k: { sport: 'bike', kind: 'fastestDistance' },
  bike_100k: { sport: 'bike', kind: 'fastestDistance' },
  bike_longest: { sport: 'bike', kind: 'longestDistance' },
  bike_most_elevation: { sport: 'bike', kind: 'mostElevation' },
  bike_power_5s: { sport: 'bike', kind: 'bestPower' },
  bike_power_1min: { sport: 'bike', kind: 'bestPower' },
  bike_power_5min: { sport: 'bike', kind: 'bestPower' },
  bike_power_20min: { sport: 'bike', kind: 'bestPower' },
  bike_power_60min: { sport: 'bike', kind: 'bestPower' },
  swim_pool_longest: { sport: 'swim', kind: 'longestDistance' },
  swim_open_water_longest: { sport: 'swim', kind: 'longestDistance' },
}

/**
 * What a record ranks.
 *
 * @param recordType - The record.
 * @returns The kind of value.
 */
export function recordKind(recordType: RecordType): RecordKind {
  return RECORDS[recordType].kind
}

/**
 * The message key of a record's name. A name such as `1 mile` is the same in either unit system.
 *
 * @param recordType - The record.
 * @returns The i18n key.
 */
export function recordLabelKey(recordType: RecordType): string {
  return `activities.records.types.${recordType}`
}

/** The id of the best efforts card on an activity's page, which a link opens the page at. */
export const BEST_EFFORTS_ANCHOR = 'best-efforts'

/**
 * The message key that names a place.
 *
 * @param rank - The place, 1 to 3.
 * @returns The i18n key.
 */
export function rankLabelKey(rank: number): string {
  if (rank === 1) {
    return 'activities.bestEfforts.ranks.first'
  }
  return rank === 2 ? 'activities.bestEfforts.ranks.second' : 'activities.bestEfforts.ranks.third'
}

/** The width of a map thumbnail as a multiple of its height. */
const THUMBNAIL_ASPECT = 3

/**
 * Where a point of a map thumbnail lies in a box the thumbnail covers, centred and cropped to it (`object-cover`).
 * The box must be a size container.
 *
 * @param position - The point.
 * @returns The CSS offsets of the point from the left and top edges of the box.
 */
export function thumbnailOffsets({ x, y }: ThumbnailPosition): { left: string; top: string } {
  const width = `max(100cqw, ${THUMBNAIL_ASPECT * 100}cqh)`
  const height = `max(100cqh, calc(100cqw / ${THUMBNAIL_ASPECT}))`
  return {
    left: `calc(50% + ${x - 0.5} * ${width})`,
    top: `calc(50% + ${y - 0.5} * ${height})`,
  }
}

/** An effort as it is shown. */
export interface FormattedEffort {
  /** The value the record ranks, or `null` when the viewer is not served it. */
  value: FormattedMetric | null
  /** The pace or speed of a time over a distance, as the sport uses; `null` for any other value. */
  tempo: FormattedMetric | null
}

/**
 * Formats the value of an effort in the user's units.
 *
 * @param effort - The effort.
 * @param units - The user's unit system.
 * @returns The value, and the pace or speed that goes with it.
 */
export function formatEffort(effort: RecordEffort, units: Units): FormattedEffort {
  const { sport, kind } = RECORDS[effort.recordType]
  const type = SPORT_ACTIVITY_TYPES[sport]
  const { elapsedSeconds, distanceMeters, averagePowerWatts, elevationGainMeters } = effort
  let value: FormattedMetric | null = null
  let tempo: FormattedMetric | null = null
  if (kind === 'fastestDistance' && elapsedSeconds !== null) {
    value = { value: formatHmsDuration(elapsedSeconds), unit: null }
    if (distanceMeters !== null && distanceMeters > 0 && elapsedSeconds > 0) {
      tempo = activityTypeUsesPace(type)
        ? formatPace(elapsedSeconds / distanceMeters, type, units)
        : formatSpeed(distanceMeters / elapsedSeconds, type, units)
    }
  } else if (kind === 'bestPower' && averagePowerWatts !== null) {
    value = { value: formatNumber(averagePowerWatts), unit: 'w' }
  } else if (kind === 'longestDistance' && distanceMeters !== null) {
    value = formatDistance(distanceMeters, type, units)
  } else if (kind === 'mostElevation' && elevationGainMeters !== null) {
    value = formatElevation(elevationGainMeters, units)
  }
  return { value, tempo }
}

/**
 * Formats the date of an effort in the zone its activity was recorded in.
 *
 * @param effort - The effort.
 * @param locale - BCP-47 locale tag controlling the output language.
 * @returns The date, or an empty string when the viewer is not told the start.
 */
export function formatEffortDate(effort: BestEffort, locale: string): string {
  return formatZonedDateTime(effort.activityStartAt, effort.timezone, locale, {
    dateStyle: 'medium',
  })
}

/** How the values of one record are plotted. */
export interface RecordChartScale {
  /** The plotted number of an effort, in the units of the axis; `NaN` when the effort has no value. */
  plot: (effort: BestEffort) => number
  /** Labels a plotted number on the axis and in the tooltip. */
  format: (value: number) => string
}

/**
 * The scale a record's efforts are charted on.
 *
 * @param recordType - The record.
 * @param units - The user's unit system.
 * @param formatMetric - Joins a value and its unit in the active locale.
 * @returns The scale.
 */
export function recordChartScale(
  recordType: RecordType,
  units: Units,
  formatMetric: (metric: FormattedMetric) => string,
): RecordChartScale {
  const { sport, kind } = RECORDS[recordType]
  const type = SPORT_ACTIVITY_TYPES[sport]
  /** The converted value, or `NaN` for one the effort does not have. */
  const plotted = (value: number | null, convert: (value: number) => number) =>
    value === null ? Number.NaN : convert(value)

  switch (kind) {
    case 'fastestDistance':
      return {
        plot: (effort) => effort.elapsedSeconds ?? Number.NaN,
        format: formatHmsDuration,
      }
    case 'bestPower':
      return {
        plot: (effort) => effort.averagePowerWatts ?? Number.NaN,
        format: (value) => formatMetric({ value: formatNumber(value), unit: 'w' }),
      }
    // Distances and elevations are converted before they are plotted, so the ticks are round in the user's units.
    case 'longestDistance': {
      const unit = distanceUnitLabel(type, units)
      // Swimming is counted in whole metres or yards, the other sports in kilometres or miles.
      const digits = sport === 'swim' ? 0 : 2
      return {
        plot: (effort) =>
          plotted(effort.distanceMeters, (meters) => distanceToDisplay(meters, type, units)),
        format: (value) =>
          formatMetric({
            value: formatNumber(value, {
              minimumFractionDigits: digits,
              maximumFractionDigits: digits,
            }),
            unit,
          }),
      }
    }
    case 'mostElevation': {
      const { unit } = formatElevation(0, units)
      return {
        plot: (effort) =>
          plotted(effort.elevationGainMeters, (meters) => elevationToDisplay(meters, units)),
        format: (value) => formatMetric({ value: formatNumber(value), unit }),
      }
    }
  }
}
