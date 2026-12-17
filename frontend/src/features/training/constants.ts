import type {
  ThresholdMetric,
  TrainingSport,
  ZoneKind,
  ZoneMethod,
} from '@/features/training/types'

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

/** The kinds of zones, in display order. Mirrors the backend `ZoneKind`. */
export const ZONE_KINDS = ['heart_rate', 'power', 'pace'] as const satisfies readonly ZoneKind[]

/** The methods a kind of zones can use, in display order. Mirrors the backend `METHODS_BY_KIND`. */
export const METHODS_BY_KIND: Record<ZoneKind, readonly ZoneMethod[]> = {
  heart_rate: ['percent_max_hr', 'percent_hrr', 'percent_threshold_hr'],
  power: ['percent_ftp'],
  pace: ['percent_threshold_pace', 'percent_css'],
}

/** The threshold metrics each method reads. Mirrors the backend `ANCHORS_BY_METHOD`. */
export const ANCHORS_BY_METHOD: Record<ZoneMethod, readonly ThresholdMetric[]> = {
  percent_max_hr: ['max_hr'],
  percent_hrr: ['max_hr', 'resting_hr'],
  percent_threshold_hr: ['threshold_hr'],
  percent_ftp: ['ftp'],
  percent_threshold_pace: ['threshold_pace'],
  percent_css: ['css'],
}

/**
 * The sports each method may be set for; `null` is "all sports". Mirrors the backend
 * `ALLOWED_SPORTS_BY_METHOD`: each is the allowed sports of the method's anchor, except that
 * heart-rate reserve reads the max heart rate's sports and FTP zones also apply to all sports.
 */
export const ALLOWED_SPORTS_BY_METHOD: Record<ZoneMethod, readonly (TrainingSport | null)[]> = {
  percent_max_hr: ALLOWED_SPORTS.max_hr,
  percent_hrr: ALLOWED_SPORTS.max_hr,
  percent_threshold_hr: ALLOWED_SPORTS.threshold_hr,
  percent_ftp: [null, ...ALLOWED_SPORTS.ftp],
  percent_threshold_pace: ALLOWED_SPORTS.threshold_pace,
  percent_css: ALLOWED_SPORTS.css,
}

/** The methods whose edges are a percentage of a pace, so they strictly decrease. Mirrors the backend `DESCENDING_METHODS`. */
export const DESCENDING_METHODS: readonly ZoneMethod[] = ['percent_threshold_pace', 'percent_css']

/** The fewest edges a set has: three zones. Mirrors the backend `MIN_EDGES`. */
export const MIN_EDGES = 2

/** The most edges a set has: ten zones. Mirrors the backend `MAX_EDGES`. */
export const MAX_EDGES = 9

/** Lowest and highest edge per method, inclusive, in whole percent. Mirrors the backend `EDGE_BOUNDS`. */
export const EDGE_BOUNDS: Record<ZoneMethod, readonly [number, number]> = {
  percent_max_hr: [1, 100],
  percent_hrr: [1, 100],
  percent_threshold_hr: [1, 300],
  percent_ftp: [1, 300],
  percent_threshold_pace: [1, 300],
  percent_css: [1, 300],
}

/**
 * The edges "Use preset" fills, per method, with the edges to use for bike where they differ.
 * Max HR and HRR take the backend's default 60/70/80/90 %; threshold HR takes Friel's zones
 * (https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/);
 * FTP takes Coggan's levels; pace takes Friel's zones as a percentage of threshold pace. Critical
 * swim speed has no standard, so no preset.
 */
export const ZONE_PRESETS: Record<
  ZoneMethod,
  { edges: readonly number[]; bike?: readonly number[] } | null
> = {
  percent_max_hr: { edges: [60, 70, 80, 90] },
  percent_hrr: { edges: [60, 70, 80, 90] },
  percent_threshold_hr: { edges: [85, 90, 95, 100, 103, 107], bike: [81, 90, 94, 100, 103, 107] },
  percent_ftp: { edges: [56, 76, 91, 106, 121, 151] },
  percent_threshold_pace: { edges: [129, 113, 105, 100, 96, 89] },
  percent_css: null,
}
