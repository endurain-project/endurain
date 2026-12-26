import type {
  ThresholdMetric,
  TrainingLoadMethod,
  TrainingSport,
  ZoneKind,
  ZoneMethod,
  ZonePreset,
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
  'climbing',
  'kitesurf',
] as const satisfies readonly TrainingSport[]

/** The sports each metric may have; `null` is "all sports". Mirrors the backend `ALLOWED_SPORTS`. */
export const ALLOWED_SPORTS: Record<ThresholdMetric, readonly (TrainingSport | null)[]> = {
  max_hr: [null, ...TRAINING_SPORTS],
  resting_hr: [null],
  threshold_hr: [null, ...TRAINING_SPORTS],
  ftp: TRAINING_SPORTS.filter((sport) => sport === 'run' || sport === 'bike'),
  threshold_pace: TRAINING_SPORTS.filter((sport) => sport === 'run'),
  css: ['swim'],
}

/** The sports with another load method than heart rate. Mirrors the backend `HEART_RATE_FIRST_SPORTS`. */
export const HEART_RATE_FIRST_SPORTS: readonly TrainingSport[] = TRAINING_SPORTS.filter((sport) =>
  [...ALLOWED_SPORTS.ftp, ...ALLOWED_SPORTS.css, ...ALLOWED_SPORTS.threshold_pace].includes(sport),
)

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

/**
 * The sports each kind of zones has default zones for, when the athlete set nothing; `null` is
 * "all sports". Mirrors the sports of the backend zone defaults: heart rate everywhere, Stryd's
 * power zones for running and Coggan's power levels for cycling, and Friel's pace zones for running.
 */
export const DEFAULT_ZONE_SPORTS: Record<ZoneKind, readonly (TrainingSport | null)[]> = {
  heart_rate: [null, ...TRAINING_SPORTS],
  power: ['run', 'bike'],
  pace: ['run'],
}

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

const ALL: readonly (TrainingSport | null)[] = [null, ...TRAINING_SPORTS]

const NOT_BIKE: readonly (TrainingSport | null)[] = [
  null,
  ...TRAINING_SPORTS.filter((sport) => sport !== 'bike'),
]

/** How Friel numbers his seven zones. */
const FRIEL_ZONE_LABELS = ['1', '2', '3', '4', '5a', '5b', '5c'] as const

/**
 * The named zone presets the form offers, per method, in display order. Standard is the backend's
 * default 60/70/80/90 % for max HR and HRR; the Friel heart-rate zones
 * (https://www.trainingpeaks.com/learn/articles/joe-friel-s-quick-guide-to-setting-zones/) are
 * one set for every sport but bike, which has its own; Coggan's power levels apply to cycling and
 * all sports; Stryd's five zones, Easy 65-80, Moderate 80-90, Threshold 90-100, Interval 100-115
 * and Repetition 115-130 % of critical power
 * (https://the5krunner.com/wp-content/uploads/2018/08/stryd-power-manual-3.pdf), to running;
 * Friel's pace zones are a percentage of threshold pace. Critical swim speed has no standard, so
 * no preset. A method's presets are all offered wherever it is allowed, the one `preferredFor`
 * the sport first.
 *
 * Zone names and labels: Coggan names its seven levels
 * (https://www.trainingpeaks.com/learn/articles/power-training-levels/), Stryd its five zones
 * (power manual above) and Polar the five zones of the percentage of max heart rate
 * (https://www.polar.com/en/guide/heart-rate-zones); Polar defines none for heart-rate reserve.
 * Friel names none and numbers his seven zones 1, 2, 3, 4, 5a, 5b and 5c.
 */
export const ZONE_PRESETS: readonly ZonePreset[] = [
  {
    id: 'standard_max_hr',
    method: 'percent_max_hr',
    edges: [60, 70, 80, 90],
    preferredFor: ALL,
    hasZoneNames: true,
  },
  { id: 'standard_hrr', method: 'percent_hrr', edges: [60, 70, 80, 90], preferredFor: ALL },
  {
    id: 'friel_run_hr',
    method: 'percent_threshold_hr',
    edges: [85, 90, 95, 100, 103, 107],
    preferredFor: NOT_BIKE,
    zoneLabels: FRIEL_ZONE_LABELS,
  },
  {
    id: 'friel_bike_hr',
    method: 'percent_threshold_hr',
    edges: [81, 90, 94, 100, 103, 107],
    preferredFor: ['bike'],
    zoneLabels: FRIEL_ZONE_LABELS,
  },
  {
    id: 'coggan',
    method: 'percent_ftp',
    edges: [56, 76, 91, 106, 121, 151],
    preferredFor: [null, 'bike'],
    hasZoneNames: true,
  },
  {
    id: 'stryd',
    method: 'percent_ftp',
    edges: [80, 90, 100, 115],
    preferredFor: ['run'],
    hasZoneNames: true,
  },
  {
    id: 'friel_pace',
    method: 'percent_threshold_pace',
    edges: [129, 113, 105, 100, 96, 89],
    preferredFor: ALL,
    zoneLabels: FRIEL_ZONE_LABELS,
  },
]

/** The methods that estimate a load: the last three of the backend `TrainingLoadMethod`. */
export const ESTIMATED_LOAD_METHODS: readonly TrainingLoadMethod[] = ['rpe', 'usual', 'assumed']

/** How often the load series is read again while the backend says its days are being recomputed. */
export const LOAD_UPDATING_POLL_MS = 5_000
