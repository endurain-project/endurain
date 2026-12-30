import type { ChartRenderOptions, ChartSection } from '@/composables/useChartProvider'
import type { GeoPoint } from '@/composables/useMapProvider'

import type { UnitKey } from '@/i18n'
import { themeColor } from '@/lib/themeColor'
import { formatFixed, formatNumber, formatPercent } from '@/utils/formatNumber'
import { celsiusToFahrenheit } from '@/utils/units'

import type {
  Activity,
  ActivityPrivacy,
  ActivityStreams,
  ActivityType,
  StreamChannel,
  StreamMetric,
} from '../types'
import {
  activityTypeIsOnWater,
  activityTypeIsRowing,
  activityTypeIsStandUpPaddling,
  activityTypeIsSwimming,
  activityTypeUsesPace,
} from './activityType'
import {
  cadenceUnitLabel,
  distanceToDisplay,
  distanceUnitLabel,
  elevationToDisplay,
  formatElevation,
  formatHmsDuration,
  formatPace,
  formatPaceClock,
  formatSpeed,
  paceToDisplaySeconds,
  speedToDisplay,
  speedUnitLabel,
  type Units,
} from './format'
import { distinctElapsedTime } from './metrics'

/** The channel of {@link ActivityStreams} each chart metric plots. */
const METRIC_CHANNEL = {
  hr: 'heartRate',
  power: 'power',
  cadence: 'cadence',
  elevation: 'elevation',
  velocity: 'speed',
  pace: 'pace',
  temperature: 'temperature',
} as const satisfies Record<StreamMetric, keyof ActivityStreams>

/** Stable display order for the metric charts. */
export const STREAM_METRIC_ORDER: readonly StreamMetric[] = [
  'pace',
  'velocity',
  'cadence',
  'hr',
  'power',
  'elevation',
  'temperature',
]

/** i18n label key for each metric chart title. */
const METRIC_TITLE_KEY: Record<StreamMetric, string> = {
  hr: 'activities.streams.heartRate',
  power: 'activities.streams.power',
  cadence: 'activities.streams.cadence',
  elevation: 'activities.streams.elevation',
  velocity: 'activities.streams.speed',
  pace: 'activities.streams.pace',
  temperature: 'activities.streams.temperature',
}

/**
 * Series colour for each metric, read from the design tokens.
 */
const METRIC_COLOR: Record<StreamMetric, string> = {
  hr: themeColor('--color-hr'),
  power: themeColor('--color-effort'),
  cadence: themeColor('--color-cadence'),
  elevation: themeColor('--color-goal'),
  velocity: themeColor('--color-info'),
  pace: themeColor('--color-brand'),
  temperature: themeColor('--color-temperature'),
}

/**
 * Maps a metric to the privacy flag that hides it from non-owners, or `null`
 * when the metric has no privacy flag (temperature).
 */
export const METRIC_PRIVACY_FIELD: Record<StreamMetric, keyof ActivityPrivacy | null> = {
  hr: 'hideHr',
  power: 'hidePower',
  cadence: 'hideCadence',
  elevation: 'hideElevation',
  velocity: 'hideSpeed',
  pace: 'hidePace',
  temperature: null,
}

/**
 * Whether a metric is relevant to show for an activity type, following the
 * pace-vs-speed split: pace for foot/water sports, speed for cycling and other
 * speed sports, and no elevation for sports on water. HR, power, cadence and
 * temperature are always relevant when present.
 *
 * @param metric - The stream metric.
 * @param activityType - Numeric activity type.
 * @returns Whether the metric should be shown for this activity type.
 */
export function isMetricRelevantForType(metric: StreamMetric, activityType: ActivityType): boolean {
  switch (metric) {
    case 'pace':
      return activityTypeUsesPace(activityType)
    case 'velocity':
      return !activityTypeUsesPace(activityType)
    case 'elevation':
      return !activityTypeIsOnWater(activityType)
    default:
      return true
  }
}

/**
 * Pace outlier threshold (in seconds for the display unit). Values slower than
 * this are dropped as GPS noise.
 *
 * @param activityType - Numeric activity type.
 * @param units - The user's unit system.
 * @returns The threshold in seconds, beyond which a pace sample is discarded.
 */
function paceThresholdSeconds(activityType: ActivityType, units: Units): number {
  if (activityTypeIsSwimming(activityType)) {
    // 10 min per 100m (metric) / per 100yd (imperial, ×1.0936).
    return units === 'imperial' ? 10 * 1.0936 * 60 : 10 * 60
  }
  if (activityTypeIsRowing(activityType) || activityTypeIsStandUpPaddling(activityType)) {
    return 10 * 60 // 10 min per 500m.
  }
  // 20 min per km (metric) / per mile (imperial, ×1.60934).
  return units === 'imperial' ? 20 * 1.60934 * 60 : 20 * 60
}

/**
 * Converts one sample of a metric's channel to its chart value. Returns `NaN` for a filtered
 * sample so the chart renders a gap.
 */
function extractValue(
  value: number,
  metric: StreamMetric,
  activityType: ActivityType,
  units: Units,
): number {
  switch (metric) {
    case 'elevation':
      return elevationToDisplay(value, units)
    case 'velocity':
      return speedToDisplay(value, activityType, units)
    case 'pace': {
      const seconds = paceToDisplaySeconds(value, activityType, units)
      return seconds > paceThresholdSeconds(activityType, units) ? Number.NaN : seconds
    }
    case 'temperature':
      return units === 'imperial' ? celsiusToFahrenheit(value) : value
    default:
      return value
  }
}

/** Builds the per-metric value formatter used for chart ticks and tooltips. */
function valueFormatter(
  metric: StreamMetric,
  activityType: ActivityType,
  units: Units,
  unitLabel: (unit: UnitKey) => string,
): (value: number) => string {
  switch (metric) {
    case 'hr':
      return (v) => `${formatNumber(v)} ${unitLabel('bpm')}`
    case 'power':
      return (v) => `${formatNumber(v)} ${unitLabel('w')}`
    case 'cadence':
      return (v) => `${formatNumber(v)} ${unitLabel(cadenceUnitLabel(activityType))}`
    case 'elevation':
      return (v) => `${formatNumber(v)} ${unitLabel(units === 'imperial' ? 'ft' : 'm')}`
    case 'velocity':
      return (v) => `${formatFixed(v, 1)} ${unitLabel(speedUnitLabel(activityType, units))}`
    case 'pace':
      return (v) => formatPaceClock(v)
    case 'temperature':
      return (v) =>
        `${formatFixed(v, 1)} ${unitLabel(units === 'imperial' ? 'fahrenheit' : 'celsius')}`
    default:
      return (v) => String(v)
  }
}

/** What the stream charts plot their samples against. */
export type ChartBasis = 'distance' | 'time'

/** i18n key naming each basis, on the switch and as the axis title. */
export const CHART_BASIS_LABEL_KEY: Record<ChartBasis, string> = {
  distance: 'activities.streams.basisDistance',
  time: 'activities.streams.basisTime',
}

/**
 * The bases the activity's charts can use, in the order the switch offers them: distance when the
 * distance channel covers ground, and always time.
 *
 * @param streams - The activity's samples.
 * @returns The available bases; the first is the default.
 */
export function chartBases(streams: ActivityStreams): ChartBasis[] {
  const coversGround = streams.distance?.some((meters) => meters !== null && meters > 0) ?? false
  return coversGround ? ['distance', 'time'] : ['time']
}

/** Milliseconds per minute: the time axis counts minutes, so Chart.js picks whole-minute ticks. */
const MS_PER_MINUTE = 60_000

/** The part of an activity between two moments, in seconds from its start. */
export interface StreamSection {
  startSeconds: number
  endSeconds: number
}

/**
 * Finds the sample closest in time to a moment, the earlier of two.
 *
 * @param streams - The activity's samples.
 * @param seconds - The moment, in seconds from the start.
 * @param isUsable - Whether the sample at an index can be the one.
 * @returns Its index, or `-1` when no sample is usable.
 */
function closestSample(
  streams: ActivityStreams,
  seconds: number,
  isUsable: (index: number) => boolean,
): number {
  let closest = -1
  let least = Infinity
  streams.offsetsMs.forEach((offset, index) => {
    const distance = Math.abs(offset - seconds * 1000)
    if (distance < least && isUsable(index)) {
      closest = index
      least = distance
    }
  })
  return closest
}

/** The x-axis of a stream chart. */
interface ChartXAxis {
  /** Each sample's position on the axis, `NaN` where it has none. */
  values: number[]
  /** i18n key of the axis title. */
  titleKey: string
  /** Formats an axis value for the ticks and the tooltip. */
  format: (value: number) => string
  /** The unit of the values, or `null` for the self-describing time axis. */
  unit: UnitKey | null
}

/**
 * Builds the x-axis of a chart: each sample's distance from the start (km/mi, or m/yd for a swim)
 * or its time from the start, as H:MM:SS.
 *
 * @param streams - The activity's samples.
 * @param basis - What to plot against; distance needs the distance channel.
 * @param activityType - The activity type (swims count metres/yards).
 * @param units - The user's unit system.
 * @returns The axis values, title, formatter and unit.
 */
function buildChartXAxis(
  streams: ActivityStreams,
  basis: ChartBasis,
  activityType: ActivityType,
  units: Units,
): ChartXAxis {
  if (basis === 'distance' && streams.distance) {
    const swim = activityTypeIsSwimming(activityType)
    return {
      values: streams.distance.map((meters) =>
        meters === null ? Number.NaN : distanceToDisplay(meters, activityType, units),
      ),
      titleKey: CHART_BASIS_LABEL_KEY.distance,
      format: (value) =>
        formatNumber(value, { minimumFractionDigits: 0, maximumFractionDigits: swim ? 0 : 2 }),
      unit: distanceUnitLabel(activityType, units),
    }
  }
  return {
    values: streams.offsetsMs.map((offset) => offset / MS_PER_MINUTE),
    titleKey: CHART_BASIS_LABEL_KEY.time,
    format: (minutes) => formatHmsDuration(Math.round(minutes * 60)),
    unit: null,
  }
}

/** Two samples of a channel more than this many times its median spacing apart break its line. */
const GAP_SPACING_FACTOR = 3

/** The shortest time between two samples of a channel, in milliseconds, that breaks its line. */
const MIN_GAP_MS = 10_000

/**
 * The time between two consecutive samples of a channel past which its line breaks: a few times the
 * channel's median spacing, and at least {@link MIN_GAP_MS}.
 *
 * @param offsetsMs - The channel's sample times in milliseconds, in order.
 * @returns The gap threshold in milliseconds.
 */
function gapThresholdMs(offsetsMs: readonly number[]): number {
  const spacings = offsetsMs
    .slice(1)
    .map((offset, index) => offset - (offsetsMs[index] ?? offset))
    .sort((a, b) => a - b)
  const middle = Math.floor(spacings.length / 2)
  const upper = spacings[middle] ?? 0
  const median = spacings.length % 2 === 0 ? ((spacings[middle - 1] ?? upper) + upper) / 2 : upper
  return Math.max(MIN_GAP_MS, GAP_SPACING_FACTOR * median)
}

/** A chart line: each point's value and its position on the x-axis. */
interface ChartLine {
  /** The values, `NaN` where the line breaks. */
  data: number[]
  /** Each value's position on the x-axis. */
  xValues: number[]
}

/**
 * Builds a channel's line from its own samples: those holding a value and a position on the x-axis.
 * A channel recorded less often than the timeline stays one line; it breaks at a value the metric
 * filters out and where two samples are further apart in time than {@link gapThresholdMs}.
 *
 * @param channel - The channel's samples, aligned with `offsetsMs`.
 * @param offsetsMs - Each sample's time in milliseconds from the activity start.
 * @param xValues - Each sample's position on the x-axis, `NaN` where it has none.
 * @param toValue - Converts a sample to its chart value, `NaN` for a filtered one.
 * @returns The line's values and positions.
 */
function buildChartLine(
  channel: StreamChannel,
  offsetsMs: readonly number[],
  xValues: readonly number[],
  toValue: (value: number) => number,
): ChartLine {
  const sampled = channel.flatMap((value, row) => {
    const x = xValues[row]
    const time = offsetsMs[row]
    return value !== null &&
      Number.isFinite(value) &&
      x !== undefined &&
      Number.isFinite(x) &&
      time !== undefined
      ? [{ value, x, time }]
      : []
  })
  const threshold = gapThresholdMs(sampled.map((sample) => sample.time))
  const line: ChartLine = { data: [], xValues: [] }
  sampled.forEach((sample, index) => {
    const previous = sampled[index - 1]
    if (previous && sample.time - previous.time > threshold) {
      line.data.push(Number.NaN)
      line.xValues.push(sample.x)
    }
    line.data.push(toValue(sample.value))
    line.xValues.push(sample.x)
  })
  return line
}

/** A single stat shown beneath a stream chart (e.g. avg/max for that metric). */
export interface StreamStat {
  /** i18n label key. */
  labelKey: string
  /** Formatted value. */
  value: string
  /** Unit key, or `null` for a unitless value. */
  unit: UnitKey | null
  /** i18n key of a short explanation shown under the value. */
  hintKey?: string
}

/** Whether a numeric activity field is present and finite. */
function statPresent(value: number | null | undefined): value is number {
  return value !== null && value !== undefined && Number.isFinite(value)
}

/**
 * Builds the summary stats shown beneath a metric's chart, drawn from the
 * activity's aggregate fields (avg/max for the metric) and, for the heart rate, the decoupling the
 * server computes from the samples.
 *
 * @param streams - The activity's samples.
 * @param metric - The chart metric.
 * @param activity - The activity domain model.
 * @param units - The user's unit system.
 * @returns The ordered stats to render under the chart.
 */
function buildStreamStats(
  streams: ActivityStreams,
  metric: StreamMetric,
  activity: Activity,
  units: Units,
): StreamStat[] {
  const type = activity.activityType
  const stats: StreamStat[] = []
  const push = (labelKey: string, formatted: { value: string; unit: UnitKey | null }): void => {
    stats.push({ labelKey, value: formatted.value, unit: formatted.unit })
  }
  const watts = (labelKey: string, value: number): void => {
    stats.push({ labelKey, value: formatNumber(value), unit: 'w' })
  }
  const ratio = (labelKey: string, value: number | null, of: number | null): void => {
    if (statPresent(value) && statPresent(of) && of > 0) {
      stats.push({ labelKey, value: formatFixed(value / of, 2), unit: null })
    }
  }
  // The summary "Time" tile already shows the activity duration, so the speed
  // and pace rows add elapsed time only when stops make it longer.
  const pushElapsedTime = (): void => {
    const elapsed = distinctElapsedTime(activity)
    if (elapsed !== null) {
      stats.push({
        labelKey: 'activities.metrics.elapsedTime',
        value: formatHmsDuration(elapsed),
        unit: null,
      })
    }
  }

  switch (metric) {
    case 'hr':
      if (statPresent(activity.averageHr)) {
        stats.push({
          labelKey: 'activities.metrics.avgHr',
          value: formatNumber(activity.averageHr),
          unit: 'bpm',
        })
      }
      if (statPresent(activity.maxHr)) {
        stats.push({
          labelKey: 'activities.metrics.maxHr',
          value: formatNumber(activity.maxHr),
          unit: 'bpm',
        })
      }
      if (streams.decouplingPercent !== null) {
        stats.push({
          labelKey: 'activities.metrics.decoupling',
          // Rounded first, and 0 added, so a gain too small to show does not read as -0.0%.
          value: formatPercent(Math.round(streams.decouplingPercent * 10) / 10 + 0, 1),
          unit: null,
          hintKey: 'activities.metrics.decouplingHint',
        })
      }
      break
    case 'power':
      if (statPresent(activity.averagePower)) {
        watts('activities.metrics.avgPower', activity.averagePower)
      }
      if (statPresent(activity.maxPower)) {
        watts('activities.metrics.maxPower', activity.maxPower)
      }
      if (statPresent(activity.normalizedPower)) {
        watts('activities.metrics.normalizedPower', activity.normalizedPower)
      }
      ratio('activities.metrics.variabilityIndex', activity.normalizedPower, activity.averagePower)
      ratio('activities.metrics.efficiencyFactor', activity.normalizedPower, activity.averageHr)
      break
    case 'cadence':
      if (statPresent(activity.averageCadence)) {
        stats.push({
          labelKey: 'activities.metrics.avgCadence',
          value: formatNumber(activity.averageCadence),
          unit: cadenceUnitLabel(type),
        })
      }
      if (statPresent(activity.maxCadence)) {
        stats.push({
          labelKey: 'activities.metrics.maxCadence',
          value: formatNumber(activity.maxCadence),
          unit: cadenceUnitLabel(type),
        })
      }
      break
    case 'elevation':
      if (statPresent(activity.elevationGain)) {
        push('activities.metrics.elevationGain', formatElevation(activity.elevationGain, units))
      }
      if (statPresent(activity.elevationLoss)) {
        push('activities.metrics.elevationLoss', formatElevation(activity.elevationLoss, units))
      }
      break
    case 'velocity':
      if (statPresent(activity.averageSpeed)) {
        push('activities.metrics.avgSpeed', formatSpeed(activity.averageSpeed, type, units))
      }
      if (statPresent(activity.maxSpeed)) {
        push('activities.metrics.maxSpeed', formatSpeed(activity.maxSpeed, type, units))
      }
      pushElapsedTime()
      break
    case 'pace':
      if (statPresent(activity.pace)) {
        push('activities.metrics.avgPace', formatPace(activity.pace, type, units))
      }
      pushElapsedTime()
      break
    case 'temperature':
      break
    default:
      break
  }
  return stats
}

/** A renderable metric chart derived from one stream. */
export interface StreamChart {
  /** The metric this chart plots. */
  metric: StreamMetric
  /** i18n key for the chart title. */
  titleKey: string
  /** Render options to hand to the chart provider. */
  render: ChartRenderOptions
  /** Summary stats shown beneath the chart. */
  stats: StreamStat[]
}

/**
 * Builds the chart of one metric from its channel, or `null` when the channel is missing or holds
 * no usable sample.
 *
 * @param streams - The activity's samples.
 * @param metric - The metric to plot.
 * @param activity - The activity domain model (type and aggregate stats).
 * @param units - The user's unit system.
 * @param unitLabel - Resolves a unit key to its localized symbol for the chart ticks and tooltips.
 * @param basis - What the chart plots against (see {@link chartBases}).
 * @returns The chart model, or `null`.
 */
export function buildStreamChart(
  streams: ActivityStreams,
  metric: StreamMetric,
  activity: Activity,
  units: Units,
  unitLabel: (unit: UnitKey) => string,
  basis: ChartBasis,
): StreamChart | null {
  const channel: StreamChannel | null = streams[METRIC_CHANNEL[metric]]
  if (!channel) {
    return null
  }

  const type = activity.activityType
  const xAxis = buildChartXAxis(streams, basis, type, units)
  const line = buildChartLine(channel, streams.offsetsMs, xAxis.values, (value) =>
    extractValue(value, metric, type, units),
  )
  if (line.data.every((value) => Number.isNaN(value))) {
    return null
  }

  return {
    metric,
    titleKey: METRIC_TITLE_KEY[metric],
    render: {
      // All metric charts render as lines with a gradient fill for visual
      // consistency. Pace is plotted on a normal (non-inverted) axis like every
      // other metric; the y-tick/tooltip formatter renders it as M:SS.
      kind: 'line',
      series: [{ label: METRIC_TITLE_KEY[metric], data: line.data, color: METRIC_COLOR[metric] }],
      xValues: line.xValues,
      xTitle: xAxis.titleKey,
      xFormat: xAxis.format,
      xUnit: xAxis.unit ? unitLabel(xAxis.unit) : '',
      valueFormat: valueFormatter(metric, type, units, unitLabel),
      zoom: true,
    },
    stats: buildStreamStats(streams, metric, activity, units),
  }
}

/**
 * Builds every metric chart for an activity, in display order and filtered by
 * (1) per-field privacy flags the viewer may see and (2) type relevance (pace
 * vs. speed, no elevation for swimming).
 *
 * @param streams - The activity's samples.
 * @param activity - The activity domain model.
 * @param units - The user's unit system.
 * @param unitLabel - Resolves a unit key to its localized symbol for the chart ticks and tooltips.
 * @param isMetricVisible - Predicate deciding whether a metric is visible to
 *   the current viewer (owner vs. privacy flags).
 * @param basis - What the charts plot against (see {@link chartBases}).
 * @returns The ordered, visible, type-relevant chart models.
 */
export function buildStreamCharts(
  streams: ActivityStreams,
  activity: Activity,
  units: Units,
  unitLabel: (unit: UnitKey) => string,
  isMetricVisible: (metric: StreamMetric) => boolean,
  basis: ChartBasis,
): StreamChart[] {
  return STREAM_METRIC_ORDER.flatMap((metric) => {
    if (!isMetricVisible(metric) || !isMetricRelevantForType(metric, activity.activityType)) {
      return []
    }
    const chart = buildStreamChart(streams, metric, activity, units, unitLabel, basis)
    return chart ? [chart] : []
  })
}

/**
 * Builds the GPS track polyline from the latitude and longitude channels, skipping samples
 * without a full position.
 *
 * @param streams - The activity's samples, or `null`/`undefined` while they are unavailable.
 * @returns Ordered geo points, or an empty array when no coordinates exist.
 */
export function extractTrackPoints(streams: ActivityStreams | null | undefined): GeoPoint[] {
  const { latitude, longitude } = streams ?? {}
  if (!latitude || !longitude) {
    return []
  }
  const points: GeoPoint[] = []
  latitude.forEach((lat, index) => {
    const lon = longitude[index]
    if (lat !== null && lon !== null && lon !== undefined) {
      // The map provider's GeoPoint uses `lng`; the backend names it `longitude`.
      points.push({ lat, lng: lon })
    }
  })
  return points
}

/** The position of a sample, or `null` when it has none. */
function pointAt(streams: ActivityStreams, index: number): GeoPoint | null {
  const lat = streams.latitude?.[index] ?? null
  const lng = streams.longitude?.[index] ?? null
  return lat === null || lng === null ? null : { lat, lng }
}

/**
 * The part of an activity's track inside a section of it.
 *
 * @param streams - The activity's samples.
 * @param section - The section.
 * @returns Ordered geo points, or an empty array when no sample in the section has a position.
 */
export function sectionPoints(streams: ActivityStreams, section: StreamSection): GeoPoint[] {
  return streams.offsetsMs.flatMap((offset, index) => {
    const inside = offset >= section.startSeconds * 1000 && offset <= section.endSeconds * 1000
    return (inside && pointAt(streams, index)) || []
  })
}

/**
 * Where the activity was at a moment of it.
 *
 * @param streams - The activity's samples.
 * @param seconds - The moment, in seconds from the start.
 * @returns The position of the closest sample that has one, or `null` when none does.
 */
export function positionAt(streams: ActivityStreams, seconds: number): GeoPoint | null {
  return pointAt(
    streams,
    closestSample(streams, seconds, (index) => pointAt(streams, index) !== null),
  )
}

/**
 * Where the activity was at the end of a section of it.
 *
 * @param streams - The activity's samples.
 * @param section - The section.
 * @returns The position of the closest sample that has one, or `null` when none does.
 */
export function sectionEnd(streams: ActivityStreams, section: StreamSection): GeoPoint | null {
  return positionAt(streams, section.endSeconds)
}

/**
 * Where a section of an activity lies on the x-axis of its charts.
 *
 * @param streams - The activity's samples.
 * @param section - The section.
 * @param basis - What the charts plot against (see {@link chartBases}).
 * @param activityType - The activity type (swims count metres/yards).
 * @param units - The user's unit system.
 * @returns The x values of the samples closest to its ends, or `null` when no sample has one.
 */
export function chartSection(
  streams: ActivityStreams,
  section: StreamSection,
  basis: ChartBasis,
  activityType: ActivityType,
  units: Units,
): ChartSection | null {
  const { values } = buildChartXAxis(streams, basis, activityType, units)
  const valueAt = (seconds: number) =>
    values[closestSample(streams, seconds, (index) => Number.isFinite(values[index]))]
  const from = valueAt(section.startSeconds)
  const to = valueAt(section.endSeconds)
  return from === undefined || to === undefined ? null : { from, to }
}
