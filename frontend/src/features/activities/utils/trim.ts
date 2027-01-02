/**
 * The stretch of a recording an activity keeps, measured the way the trim route measures it.
 *
 * A trimmed activity's streams are served from its first kept sample, so their offsets restart at it while the route
 * wants bounds measured from the instant the recording began. A strip that draws the served series therefore picks
 * offsets in one frame and hands the server bounds in the other, which is what {@link recordingBounds} is for.
 */
import type { GeoPoint } from '@/composables/useMapProvider'
import type { UnitKey } from '@/i18n'

import { formatDistance, formatHmsDuration, type Units } from './format'

import type {
  Activity,
  ActivityStreams,
  ActivitySummary,
  ActivityType,
  TrimPreview,
  TrimWindow,
} from '../types'

/**
 * The stretch an open trim strip is drafting, in both frames its consumers need.
 *
 * The map draws {@link points}, which are read off the served series, while the figures a preview asks
 * for are bounded by {@link window}, measured from the instant the recording began. Both come from one
 * handle position, so the strip hands them over together and the map and the tiles cannot fall behind
 * each other by a step of the drag.
 */
export interface TrimDraft {
  window: TrimWindow
  points: GeoPoint[]
}

/**
 * The activity the metric tiles should read: the activity as it stands, saying what a trimmed one would.
 *
 * A preview answers every value the tiles read of an activity, and calls them by the same names, so the
 * two fit together by substitution rather than by a per-field blend. An activity's name, sport and start
 * are not the preview's to speak for and stay as they are.
 *
 * @param activity - The activity as it stands.
 * @param preview - What the drafted stretch would give, or `null` while none is being asked about.
 * @returns The activity for the tiles: the preview's values over the activity's own.
 */
export function withTrimPreview(
  activity: ActivitySummary,
  preview: TrimPreview | null,
): ActivitySummary & TrimPreview {
  return { ...activity, ...preview }
}

/**
 * The window to send for bounds read off the activity's own served series.
 *
 * @param activity - The activity, whose trim window says how far its served offsets sit from the recording's start.
 * @param startMs - Offset of the first sample to keep, on the served series.
 * @param endMs - Offset of the last sample to keep, on the served series.
 * @returns The bounds measured from the instant the recording began.
 */
export function recordingBounds(activity: Activity, startMs: number, endMs: number): TrimWindow {
  const shift = activity.trimStartMs ?? 0
  return { startMs: shift + startMs, endMs: shift + endMs }
}

/**
 * What the kept stretch adds up to, as the samples say it.
 *
 * Both numbers are the span between the first and last sample inside the window, which is what the server computes when
 * it re-derives the activity from the kept samples: a window whose bounds fall between samples keeps the samples it
 * covers and says nothing about the gaps outside them. A series without a distance channel has no distance to report.
 *
 * @param streams - The activity's samples, as served.
 * @param startMs - Offset of the first sample to keep, on the served series.
 * @param endMs - Offset of the last sample to keep, on the served series.
 * @returns The kept duration in seconds and, when the activity counts distance, its kept distance in metres.
 */
export function keptSpan(
  streams: ActivityStreams,
  startMs: number,
  endMs: number,
): { seconds: number; meters: number | null } {
  const offsets = streams.offsetsMs
  const kept = offsets.filter((offset) => offset >= startMs && offset <= endMs)
  const first = kept[0]
  const last = kept[kept.length - 1]
  if (first === undefined || last === undefined) {
    return { seconds: 0, meters: null }
  }
  const distance = keptValues(streams.distance, offsets, startMs, endMs)
  const start = distance[0]
  const end = distance[distance.length - 1]
  return {
    seconds: (last - first) / 1000,
    meters: start === undefined || end === undefined ? null : end - start,
  }
}

/**
 * The kept stretch's duration and distance, formatted for the card's caption.
 *
 * @param span - The kept duration in seconds and, when the activity counts distance, its metres.
 * @param activityType - The activity's type, which decides the distance unit a swimmer reads in.
 * @param units - The unit system to present the distance in.
 * @param withUnit - Joins a formatted value and its unit for display.
 * @returns The pieces to translate as `kept`, in the language-neutral order duration then distance.
 */
export function keptSpanParts(
  span: { seconds: number; meters: number | null },
  activityType: ActivityType,
  units: Units,
  withUnit: (value: string, unit: UnitKey | null) => string,
): { duration: string; distance: string | null } {
  const meters = formatDistance(span.meters, activityType, units)
  return {
    duration: formatHmsDuration(span.seconds),
    distance: span.meters === null ? null : withUnit(meters.value, meters.unit),
  }
}

/**
 * The offset of the sample nearest an offset picked by hand.
 *
 * A window may name any offset, since the first kept sample is simply the first at or after it, but a handle that
 * reads the offset of a real sample tells the same time the stored window will keep.
 *
 * @param offsetsMs - Each sample's offset on the served series, ascending.
 * @param ms - The offset to place, as a pointer or key press gave it.
 * @returns The nearest sample offset, or `ms` when the series has no samples.
 */
export function snapToSample(offsetsMs: number[], ms: number): number {
  let nearest = ms
  let best = Number.POSITIVE_INFINITY
  for (const offset of offsetsMs) {
    const distance = Math.abs(offset - ms)
    if (distance < best) {
      nearest = offset
      best = distance
    }
  }
  return nearest
}

/**
 * The channel the trim strip draws its profile from: the first of these the activity has.
 *
 * The strip is owner-only, so no privacy flag hides a channel from it, and a profile gives the drag
 * something to aim at: the heart rate dropping to rest is where a ride actually ended.
 */
const PROFILE_CHANNELS = ['heartRate', 'power', 'cadence', 'elevation', 'speed', 'pace'] as const

/**
 * The channel the strip plots, or `null` when the activity has none worth drawing.
 *
 * @param streams - The activity's samples, as served.
 * @returns The channel to draw, or `null`.
 */
export function profileChannel(streams: ActivityStreams): readonly (number | null)[] | null {
  for (const channel of PROFILE_CHANNELS) {
    const values = streams[channel]
    if (values && values.some((value) => value !== null && value !== undefined)) {
      return values
    }
  }
  return null
}

/**
 * The positioned samples inside the kept stretch, for the map to draw while a trim is being drafted.
 *
 * The map shows the whole kept recording faded with this stretch bright over it, so the cut is visible
 * before it is applied. A window covering every sample returns every point, which is how the route
 * already looks, so callers pass `null` instead in that case.
 *
 * @param streams - The activity's samples, as served.
 * @param startMs - Offset of the first sample to keep, on the served series.
 * @param endMs - Offset of the last sample to keep, on the served series.
 * @returns The kept positions in order, empty when the series has no positions.
 */
export function keptTrackPoints(
  streams: ActivityStreams,
  startMs: number,
  endMs: number,
): GeoPoint[] {
  const { offsetsMs, latitude, longitude } = streams
  if (!latitude || !longitude) {
    return []
  }
  const points: GeoPoint[] = []
  offsetsMs.forEach((offset, index) => {
    if (offset < startMs || offset > endMs) {
      return
    }
    const lat = latitude[index]
    const lng = longitude[index]
    if (lat !== null && lat !== undefined && lng !== null && lng !== undefined) {
      points.push({ lat, lng })
    }
  })
  return points
}

/**
 * The values of one channel inside the kept stretch.
 *
 * @param channel - The channel to read, or `null` when the activity has none.
 * @param offsetsMs - Each sample's offset on the served series.
 * @param startMs - Offset of the first sample to keep.
 * @param endMs - Offset of the last sample to keep.
 * @returns The channel's values of the kept samples, in order, missing samples left out.
 */
function keptValues(
  channel: readonly (number | null)[] | null | undefined,
  offsetsMs: number[],
  startMs: number,
  endMs: number,
): number[] {
  if (!channel) {
    return []
  }
  const values: number[] = []
  offsetsMs.forEach((offset, index) => {
    if (offset < startMs || offset > endMs) {
      return
    }
    const value = channel[index]
    if (value !== null && value !== undefined) {
      values.push(value)
    }
  })
  return values
}
