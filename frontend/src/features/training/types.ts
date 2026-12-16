import type { Schemas } from '@/types'

/** Raw threshold value payload (snake_case wire shape). */
export type ThresholdDto = Schemas['TrainingThresholdRead']
/** Create body. */
export type ThresholdCreateDto = Schemas['TrainingThresholdCreate']
/** PATCH body. */
export type ThresholdUpdateDto = Schemas['TrainingThresholdUpdate']
/** Raw effective-values payload. */
export type EffectiveThresholdsDto = Schemas['TrainingThresholdsEffectiveRead']

/** Raw daily training load series payload. */
export type TrainingLoadSeriesDto = Schemas['TrainingLoadSeriesRead']
/** Raw per-activity training load payload. */
export type ActivityTrainingLoadDto = Schemas['ActivityTrainingLoadRead']

/** The method that gave an activity's load. */
export type TrainingLoadMethod = Schemas['TrainingLoadMethod']

/** A threshold metric. */
export type ThresholdMetric = Schemas['ThresholdMetric']
/** A sport a threshold can be specific to. */
export type TrainingSport = Schemas['TrainingSport']
/** Where an effective value came from. */
export type ThresholdSource = Schemas['ThresholdSource']

/**
 * A recorded threshold value, mapped from {@link ThresholdDto}.
 *
 * @property id - Stable unique identifier.
 * @property version - The row version, sent back in `If-Match`.
 * @property metric - Which threshold.
 * @property sport - The sport it is specific to, `null` for all sports.
 * @property value - In the metric's stored unit: bpm, W, s/km or s/100 m.
 * @property effectiveFrom - ISO local date (`YYYY-MM-DD`) the value takes effect.
 */
export interface Threshold {
  id: string
  version: number
  metric: ThresholdMetric
  sport: TrainingSport | null
  value: number
  effectiveFrom: string
}

/** The fields the form sends on create. */
export interface ThresholdInput {
  metric: ThresholdMetric
  sport: TrainingSport | null
  value: number
  effectiveFrom: string
}

/** The fields the form sends on edit. */
export interface ThresholdEdit {
  value: number
  effectiveFrom: string
}

/**
 * One effective value.
 *
 * @property value - In the metric's stored unit; a measured value can have a fraction.
 * @property source - Where the value came from.
 * @property asOf - ISO local date the value is as of.
 */
export interface EffectiveThreshold {
  value: number
  source: ThresholdSource
  asOf: string
}

/** Every effective value for a date and sport; a metric is `null` when none is known. */
export type EffectiveThresholds = Record<ThresholdMetric, EffectiveThreshold | null>

/**
 * The training load numbers of one local day.
 *
 * @property date - ISO local date (`YYYY-MM-DD`).
 * @property load - The day's activity load; 100 is one hour at threshold.
 * @property fitness - Chronic load at the end of the day.
 * @property fatigue - Acute load at the end of the day.
 * @property form - Fitness minus fatigue going into the day.
 */
export interface TrainingLoadDay {
  date: string
  load: number
  fitness: number
  fatigue: number
  form: number
}

/**
 * The daily training load of a window, oldest day first.
 *
 * @property startDate - ISO local date of the first day.
 * @property endDate - ISO local date of the last day.
 * @property days - One entry per day.
 */
export interface TrainingLoadSeries {
  startDate: string
  endDate: string
  days: TrainingLoadDay[]
}

/**
 * A date window that ends on the user's today, which the backend resolves in the user's own timezone.
 *
 * @property startDate - ISO local date of the first day.
 */
export interface TrainingLoadRange {
  startDate: string
}

/**
 * The threshold an activity's load was measured against.
 *
 * @property metric - Which threshold.
 * @property value - In the metric's stored unit: bpm, W, s/km or s/100 m.
 * @property source - Where the value came from.
 */
export interface ActivityLoadThreshold {
  metric: ThresholdMetric
  value: number
  source: ThresholdSource
}

/**
 * The training load of one activity and how it was computed.
 *
 * @property activityId - The activity.
 * @property load - The load, `null` when no method applies.
 * @property intensityFactor - Intensity as a fraction of the threshold, `null` for heart rate or no load.
 * @property method - The method that gave the load; `null` when there is none, and for a multisport sum.
 * @property threshold - The threshold used, `null` when there is none.
 * @property missingThresholds - Thresholds that would give the activity a load.
 */
export interface ActivityTrainingLoad {
  activityId: string
  load: number | null
  intensityFactor: number | null
  method: TrainingLoadMethod | null
  threshold: ActivityLoadThreshold | null
  missingThresholds: ThresholdMetric[]
  sport: TrainingSport | null
}
