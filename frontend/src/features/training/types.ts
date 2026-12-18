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
