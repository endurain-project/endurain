import type { UnitKey } from '@/i18n'

import type { Threshold, ThresholdMetric, TrainingSport } from '@/features/training/types'

import {
  METERS_PER_MILE,
  METERS_PER_YARD,
  formatPaceClock,
  type Units,
} from '@/features/activities/utils/format'
import { formatNumber } from '@/utils/formatNumber'

/** The distance a pace is shown per, and its unit key in `units.json`. */
export interface PaceUnit {
  /** Metres the displayed pace covers. */
  meters: number
  /** Key under `units.` for the label. */
  unitKey: 'minPerKm' | 'minPerMi' | 'minPer500m' | 'minPer100m' | 'minPer100yd'
}

/** A threshold metric whose value is a pace. */
export type PaceMetric = 'threshold_pace' | 'css'

/** A formatted threshold value split into its text and unit key. */
export interface FormattedThreshold {
  /** The formatted value, without its unit. */
  value: string
  /** The unit key under `units.`. */
  unit: UnitKey
}

/** Rowing and stand-up paddling are paced per 500 m, as their activities are. */
const PER_500M_SPORTS: readonly TrainingSport[] = ['rowing', 'stand_up_paddling']

/**
 * Whether a sport is paced per 500 m.
 *
 * @param sport - The sport, `null` for all sports.
 * @returns True for rowing and stand-up paddling.
 */
export function isPer500mSport(
  sport: TrainingSport | null,
): sport is 'rowing' | 'stand_up_paddling' {
  return sport !== null && PER_500M_SPORTS.includes(sport)
}

/** The metres the stored value of each pace metric is per. */
const STORED_PACE_METERS: Record<PaceMetric, number> = { threshold_pace: 1000, css: 100 }

/**
 * Whether a metric is a pace, shown and entered as `m:ss`.
 *
 * @param metric - The threshold metric.
 * @returns True for threshold pace and critical swim speed.
 */
export function isPaceMetric(metric: ThresholdMetric): metric is PaceMetric {
  return metric === 'threshold_pace' || metric === 'css'
}

/**
 * Resolves the distance a pace metric is shown per.
 *
 * @param metric - The pace metric.
 * @param sport - The sport of the value, `null` for all sports.
 * @param units - The user's unit system.
 * @returns The display distance and its unit key.
 */
export function paceUnitFor(
  metric: PaceMetric,
  sport: TrainingSport | null,
  units: Units,
): PaceUnit {
  if (metric === 'css') {
    return units === 'imperial'
      ? { meters: 100 * METERS_PER_YARD, unitKey: 'minPer100yd' }
      : { meters: 100, unitKey: 'minPer100m' }
  }
  if (isPer500mSport(sport)) {
    return { meters: 500, unitKey: 'minPer500m' }
  }
  return units === 'imperial'
    ? { meters: METERS_PER_MILE, unitKey: 'minPerMi' }
    : { meters: 1000, unitKey: 'minPerKm' }
}

/**
 * Converts a stored pace to seconds per the display distance.
 *
 * @param metric - The pace metric.
 * @param stored - The stored value: s/km or s/100 m.
 * @param unit - The display distance.
 * @returns Seconds per the display distance.
 */
export function storedPaceToDisplaySeconds(
  metric: PaceMetric,
  stored: number,
  unit: PaceUnit,
): number {
  return (stored / STORED_PACE_METERS[metric]) * unit.meters
}

/**
 * Converts seconds per the display distance to the stored value, rounded to the second.
 *
 * @param metric - The pace metric.
 * @param seconds - Seconds per the display distance.
 * @param unit - The display distance.
 * @returns The stored value: s/km or s/100 m.
 */
export function displaySecondsToStoredPace(
  metric: PaceMetric,
  seconds: number,
  unit: PaceUnit,
): number {
  return Math.round((seconds / unit.meters) * STORED_PACE_METERS[metric])
}

/**
 * Parses `m:ss` or `mm:ss` into seconds.
 *
 * @param text - The typed pace.
 * @returns The seconds, or `null` when malformed.
 */
export function parsePaceClock(text: string): number | null {
  const match = /^(\d{1,2}):([0-5]\d)$/.exec(text.trim())
  return match ? Number(match[1]) * 60 + Number(match[2]) : null
}

/**
 * Formats a threshold value in the viewer's units.
 *
 * @param metric - The threshold metric.
 * @param value - The value in the metric's stored unit.
 * @param sport - The sport of the value, `null` for all sports.
 * @param units - The user's unit system.
 * @returns The formatted value and its unit key.
 */
export function formatThresholdValue(
  metric: ThresholdMetric,
  value: number,
  sport: TrainingSport | null,
  units: Units,
): FormattedThreshold {
  if (isPaceMetric(metric)) {
    const unit = paceUnitFor(metric, sport, units)
    return {
      value: formatPaceClock(storedPaceToDisplaySeconds(metric, value, unit)),
      unit: unit.unitKey,
    }
  }
  return {
    value: formatNumber(value, { minimumFractionDigits: 0, maximumFractionDigits: 1 }),
    unit: metric === 'ftp' ? 'w' : 'bpm',
  }
}

/**
 * Picks the value in force on a date among one scope's rows, by the backend rule: the latest row
 * from a day on or before the date, else the earliest row.
 *
 * @param rows - The rows of one metric and sport.
 * @param today - ISO local date to resolve for.
 * @returns The row in force, or `null` when there are none.
 */
export function currentThreshold(rows: readonly Threshold[], today: string): Threshold | null {
  const sorted = [...rows].sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom))
  const started = sorted.filter((row) => row.effectiveFrom <= today)
  return started[started.length - 1] ?? sorted[0] ?? null
}
