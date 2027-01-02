import type { ActivityType } from '@/features/activities/types'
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
/** Raw training load settings payload. */
export type TrainingLoadSettingsDto = Schemas['TrainingLoadSettingsRead']
/** PUT body of the training load settings. */
export type TrainingLoadSettingsUpdateDto = Schemas['TrainingLoadSettingsUpdate']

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
 * @property value - In the metric's stored unit; a measured value or a detected heart rate can have a fraction.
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
 * The training load of one activity type on one local day.
 *
 * @property activityType - The type; a leg of a multisport activity counts under its own.
 * @property load - The load of the day's activities of the type; 100 is one hour at threshold.
 */
export interface TrainingLoadType {
  activityType: ActivityType
  load: number
}

/**
 * The training load numbers of one local day.
 *
 * @property date - ISO local date (`YYYY-MM-DD`).
 * @property load - The day's activity load; 100 is one hour at threshold.
 * @property byType - The load of each activity type of the day, each rounded on its own.
 * @property fitness - Chronic load at the end of the day.
 * @property fatigue - Acute load at the end of the day.
 * @property form - Fitness minus fatigue going into the day.
 */
export interface TrainingLoadDay {
  date: string
  load: number
  byType: TrainingLoadType[]
  fitness: number
  fatigue: number
  form: number
}

/**
 * The load of the 7 days before the last day of a window, against the weeks before them.
 *
 * @property detailLocked - Whether they read a day older than the detail the account sees; the rest is then `null`.
 * @property load - Their load; 100 is one hour at threshold. `null` only with `detailLocked`.
 * @property changePercent - Change from the average week before them, `null` with too little history.
 * @property previousLoads - Load of each of the up to 4 whole weeks before them, oldest first; empty with too little
 *   history, `null` only with `detailLocked`.
 */
export interface TrainingWeekLoad {
  detailLocked: boolean
  load: number | null
  changePercent: number | null
  previousLoads: number[] | null
}

/**
 * The trend of the average daily load; both numbers are `null` with too little history or too few days with a load.
 *
 * @property detailLocked - Whether both numbers are withheld, and `null`, because the day they compare with is older
 *   than the detail the account sees; `false` when they are `null` for another reason.
 * @property changePercent - Change of the average over 28 days.
 * @property averageLoad - The average on the last day of the window.
 */
export interface TrainingLoadTrend {
  detailLocked: boolean
  changePercent: number | null
  averageLoad: number | null
}

/**
 * The daily training load of a window, oldest day first.
 *
 * @property startDate - ISO local date of the first day.
 * @property endDate - ISO local date of the last day.
 * @property days - One entry per day after the ones left out.
 * @property updating - Whether the loads are being recomputed after a change; `days`, `week` and `trend` are from before it.
 * @property lockedDays - How many days at the start of the window are left out as older than the detail the account
 *   sees; 0 when the whole window is served.
 * @property detailDays - How many days back the account sees detail; `null` when the whole window is served.
 * @property week - The 7 days before the last day.
 * @property trend - The trend on the last day.
 */
export interface TrainingLoadSeries {
  startDate: string
  endDate: string
  days: TrainingLoadDay[]
  updating: boolean
  lockedDays: number
  detailDays: number | null
  week: TrainingWeekLoad
  trend: TrainingLoadTrend
}

/**
 * A date window of the training load.
 *
 * @property startDate - ISO local date of the first day.
 * @property endDate - ISO local date of the last day; without it the window ends on the user's today, which the backend
 *   resolves in the user's own timezone.
 */
export interface TrainingLoadRange {
  startDate: string
  endDate?: string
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
 * @property detailLocked - Whether the activity is older than the days the account sees in detail, so nothing else is set.
 * @property load - The load, measured or estimated; `null` only when no method measures it and the activity has no
 *   active time to estimate it over, or for a multisport sum none of whose legs has a load.
 * @property intensityFactor - Intensity as a fraction of the threshold, `null` for heart rate, an estimate, a multisport sum or no load.
 * @property method - The method that measured or estimated the load; `null` with no load, and for a multisport sum.
 * @property threshold - The threshold used, `null` when there is none.
 * @property missingThresholds - Thresholds that would give the activity a measured load, in place of an estimate or none.
 */
export interface ActivityTrainingLoad {
  activityId: string
  detailLocked: boolean
  load: number | null
  intensityFactor: number | null
  method: TrainingLoadMethod | null
  threshold: ActivityLoadThreshold | null
  missingThresholds: ThresholdMetric[]
}

/** Raw zone set payload (snake_case wire shape). */
export type ZoneSetDto = Schemas['TrainingZoneSetRead']
/** Create body. */
export type ZoneSetCreateDto = Schemas['TrainingZoneSetCreate']
/** PUT body. */
export type ZoneSetReplaceDto = Schemas['TrainingZoneSetReplace']
/** Raw effective-zones payload. */
export type EffectiveZonesDto = Schemas['TrainingZonesEffectiveRead']

/** What a set of zones divides. */
export type ZoneKind = Schemas['ZoneKind']
/** How the edges of a set of zones are read. */
export type ZoneMethod = Schemas['ZoneMethod']

/** The id of a named zone preset; names its translation under `training.zones.preset`. */
export type ZonePresetId =
  | 'standard_max_hr'
  | 'standard_hrr'
  | 'friel_run_hr'
  | 'friel_bike_hr'
  | 'coggan'
  | 'stryd'
  | 'friel_pace'

/**
 * A named set of edges a method offers.
 *
 * @property id - Which preset this is.
 * @property method - How the edges are read.
 * @property edges - The edges, in whole percent of the method's anchor.
 * @property preferredFor - The sports (`null` is all sports) the preset comes first for.
 * @property zoneLabels - What the model calls each zone, in order, when not 1, 2, 3 and so on.
 * @property hasZoneNames - Whether the model names its zones, under `training.zones.zoneName`.
 */
export interface ZonePreset {
  id: ZonePresetId
  method: ZoneMethod
  edges: readonly number[]
  preferredFor: readonly (TrainingSport | null)[]
  zoneLabels?: readonly string[]
  hasZoneNames?: boolean
}

/**
 * A saved set of zones, mapped from {@link ZoneSetDto}.
 *
 * @property id - Stable unique identifier.
 * @property version - The row version, sent back in `If-Match`.
 * @property kind - What the zones divide.
 * @property sport - The sport it is for, `null` for all sports.
 * @property method - How the edges are read.
 * @property edgesPercent - The edges, in whole percent of the method's anchor.
 */
export interface ZoneSet {
  id: string
  version: number
  kind: ZoneKind
  sport: TrainingSport | null
  method: ZoneMethod
  edgesPercent: number[]
}

/** The fields the form sends on create. */
export interface ZoneSetInput {
  kind: ZoneKind
  sport: TrainingSport | null
  method: ZoneMethod
  edgesPercent: number[]
}

/** The fields the form sends on replace; the kind and sport of a set never change. */
export interface ZoneSetEdit {
  method: ZoneMethod
  edgesPercent: number[]
}

/**
 * The zones in force for one kind.
 *
 * @property method - How the edges are read.
 * @property edgesPercent - The edges, in whole percent of the method's anchor.
 * @property isDefault - Whether the athlete set nothing and the default applies.
 * @property zoneSetId - The saved set in force, `null` for a default.
 * @property edges - The edges in bpm, watts or metres per second, ascending; `null` when a threshold the method needs is unknown.
 */
export interface EffectiveZones {
  method: ZoneMethod
  edgesPercent: number[]
  isDefault: boolean
  zoneSetId: string | null
  edges: number[] | null
}

/** The zones in force per kind; a kind is `null` when no set and no default applies. */
export type EffectiveZonesByKind = Record<ZoneKind, EffectiveZones | null>

/**
 * How the training load is measured, mapped from {@link TrainingLoadSettingsDto}.
 *
 * @property heartRateFirstSports - The sports measured by heart rate before any other method.
 * @property version - The row version, sent back in `If-Match`.
 */
export interface TrainingLoadSettings {
  heartRateFirstSports: TrainingSport[]
  version: number
}
