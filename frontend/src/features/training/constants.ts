import type { ThresholdMetric, TrainingSport } from '@/features/training/types'

/** The metrics, in display order. */
export const THRESHOLD_METRICS = [
  'max_hr',
  'resting_hr',
  'threshold_hr',
  'ftp',
  'threshold_pace',
  'css',
] as const satisfies readonly ThresholdMetric[]

/** Every sport, in display order. Mirrors the backend `TrainingSport` enum. */
export const TRAINING_SPORTS = [
  'run',
  'bike',
  'swim',
  'walk',
  'hike',
  'rowing',
  'snow_ski',
  'snowboard',
  'windsurf',
  'stand_up_paddling',
  'surf',
  'kayaking',
  'sailing',
  'snow_shoeing',
  'inline_skating',
] as const satisfies readonly TrainingSport[]

/** The sports each metric may have; `null` is "all sports". Mirrors the backend `ALLOWED_SPORTS`. */
export const ALLOWED_SPORTS: Record<ThresholdMetric, readonly (TrainingSport | null)[]> = {
  max_hr: [null, ...TRAINING_SPORTS],
  resting_hr: [null],
  threshold_hr: [null, ...TRAINING_SPORTS],
  ftp: TRAINING_SPORTS,
  threshold_pace: TRAINING_SPORTS.filter((sport) => sport !== 'swim'),
  css: ['swim'],
}

/** Lowest and highest value per metric, in the stored unit. Mirrors the backend `VALUE_BOUNDS`. */
export const VALUE_BOUNDS: Record<ThresholdMetric, readonly [number, number]> = {
  max_hr: [30, 250],
  resting_hr: [20, 150],
  threshold_hr: [30, 250],
  ftp: [1, 2500],
  threshold_pace: [60, 1800],
  css: [30, 600],
}
