import type { Schemas } from '@/types'

/** Raw threshold value payload (snake_case wire shape). */
export type ThresholdDto = Schemas['TrainingThresholdRead']
/** Create body. */
export type ThresholdCreateDto = Schemas['TrainingThresholdCreate']
/** PATCH body. */
export type ThresholdUpdateDto = Schemas['TrainingThresholdUpdate']
/** Raw effective-values payload. */
export type EffectiveThresholdsDto = Schemas['TrainingThresholdsEffectiveRead']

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
 * @property source - Whether the athlete entered the value (`entered`) or it was detected from an activity (`detected`).
 * @property activityId - The activity a detected value came from, `null` for an entered value.
 */
export interface Threshold {
  id: string
  version: number
  metric: ThresholdMetric
  sport: TrainingSport | null
  value: number
  effectiveFrom: string
  source: ThresholdSource
  activityId: string | null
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
