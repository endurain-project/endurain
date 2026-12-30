import type {
  ActivityLap,
  ActivityLength,
  ActivitySummary,
  SwimStroke,
} from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { StreamChart, StreamStat } from '@/features/activities/utils/streams'

import { themeColor } from '@/lib/themeColor'
import { formatNumber } from '@/utils/formatNumber'

import { formatHmsDuration, formatPace } from './format'
import { normalizeLaps } from './laps'

/** i18n key of each stroke's name. */
export const SWIM_STROKE_LABEL_KEY: Record<SwimStroke, string> = {
  freestyle: 'activities.swimStrokes.freestyle',
  backstroke: 'activities.swimStrokes.backstroke',
  breaststroke: 'activities.swimStrokes.breaststroke',
  butterfly: 'activities.swimStrokes.butterfly',
  drill: 'activities.swimStrokes.drill',
  mixed: 'activities.swimStrokes.mixed',
  im: 'activities.swimStrokes.im',
}

/** What the lengths of one lap add up to. */
export interface LapSwim {
  /** Average SWOLF of the lap's lengths; `null` unless each has a time and strokes. */
  swolf: number | null
  /** The stroke of the lap, `mixed` for several; `null` when no length names one. */
  stroke: SwimStroke | null
}

/** The chart of a pool swim's lengths. */
export type LengthsChart = Omit<StreamChart, 'metric'>

/**
 * The average SWOLF of a pool swim: the seconds and the strokes of a length, added up.
 *
 * @param activity - The activity domain model.
 * @returns The average, or `null` when the time, the strokes or the length count is missing.
 */
export function averageSwolf(activity: ActivitySummary): number | null {
  const { totalTimerTime, totalCycles, lengthCount } = activity
  return totalTimerTime && totalCycles && lengthCount
    ? (totalTimerTime + totalCycles) / lengthCount
    : null
}

/**
 * The SWOLF of one length.
 *
 * @param length - The pool length.
 * @returns Its seconds plus its strokes, or `null` when either is missing.
 */
function lengthSwolf(length: ActivityLength): number | null {
  return length.duration === null || length.strokes === null
    ? null
    : length.duration + length.strokes
}

/**
 * Sums up the lengths of each lap for the laps table.
 *
 * @param lengths - The activity's pool lengths.
 * @returns The laps that have lengths, by their place in the activity's laps, from 1.
 */
export function summarizeLapSwims(lengths: readonly ActivityLength[]): Map<number, LapSwim> {
  const byLap = new Map<number, ActivityLength[]>()
  for (const length of lengths) {
    if (length.lapNumber !== null) {
      byLap.set(length.lapNumber, [...(byLap.get(length.lapNumber) ?? []), length])
    }
  }
  return new Map(
    [...byLap].map(([lap, own]) => {
      const swolfs = own.map(lengthSwolf).filter((swolf) => swolf !== null)
      const strokes = new Set(
        own.map((length) => length.swimStroke).filter((name) => name !== null),
      )
      const [stroke = null] = strokes
      return [
        lap,
        {
          swolf:
            swolfs.length === own.length
              ? swolfs.reduce((sum, swolf) => sum + swolf, 0) / own.length
              : null,
          stroke: strokes.size > 1 ? 'mixed' : stroke,
        },
      ]
    }),
  )
}

/**
 * Builds the chart of a pool swim's lengths: a bar for each, its seconds and its strokes stacked, so
 * its height is the SWOLF of the length, with a line where a lap starts. What the owner hides is `null`
 * on every length and leaves the other alone; a length without a time has no pace either.
 *
 * @param lengths - The activity's pool lengths, in the order they were swum.
 * @param laps - The activity's laps, whose rests are summed up beneath the chart.
 * @param activity - The swim, for its pool and its stroke.
 * @param units - The viewer's unit system, for the pace.
 * @param t - Translates an i18n key.
 * @returns The chart and the stats beneath it, or `null` when no length has a time or strokes.
 */
export function buildLengthsChart(
  lengths: readonly ActivityLength[],
  laps: ActivityLap[],
  activity: ActivitySummary,
  units: Units,
  t: (key: string) => string,
): LengthsChart | null {
  const counted = lengths.map((length) => length.strokes).filter((strokes) => strokes !== null)
  const hasTimes = lengths.some((length) => length.duration !== null)
  const hasStrokes = counted.length > 0
  const { activityType, poolLength, swimStroke } = activity
  if (!hasTimes && !hasStrokes) {
    return null
  }

  const stats: StreamStat[] = [
    { labelKey: 'activities.lengths.title', value: formatNumber(lengths.length), unit: null },
  ]
  if (hasStrokes) {
    const total = counted.reduce((sum, strokes) => sum + strokes, 0)
    stats.push(
      { labelKey: 'activities.laps.strokes', value: formatNumber(total), unit: null },
      {
        labelKey: 'activities.lengths.strokesPerLength',
        value: formatNumber(total / counted.length, { maximumFractionDigits: 1 }),
        unit: null,
      },
    )
  }
  if (swimStroke) {
    stats.push({
      labelKey: 'activities.lengths.stroke',
      value: t(SWIM_STROKE_LABEL_KEY[swimStroke]),
      unit: null,
    })
  }

  // The laps table dims these same laps, so the two agree on what is a rest.
  const rest = normalizeLaps(laps, activityType)
    .filter(({ isRest }) => isRest)
    .reduce((sum, { lap }) => sum + (lap.totalElapsedTime ?? 0), 0)
  if (rest > 0) {
    stats.push({ labelKey: 'activities.lengths.rest', value: formatHmsDuration(rest), unit: null })
  }

  const formatTime = (seconds: number): string => {
    // Rounded as the strokes are whole, so the two add up to the SWOLF shown.
    const time = formatHmsDuration(Math.round(seconds))
    if (!poolLength) {
      return time
    }
    const pace = formatPace(seconds / poolLength, activityType, units)
    return `${time} (${pace.value} ${t(`units.${pace.unit}`)})`
  }

  return {
    titleKey: 'activities.lengths.title',
    render: {
      kind: 'bar',
      labels: lengths.map((length) => formatNumber(length.number)),
      xTitle: 'activities.lengths.length',
      series: [
        ...(hasTimes
          ? [
              {
                label: 'activities.metrics.time',
                data: lengths.map((length) => length.duration ?? Number.NaN),
                color: themeColor('--color-brand'),
                valueFormat: formatTime,
              },
            ]
          : []),
        ...(hasStrokes
          ? [
              {
                label: 'activities.laps.strokes',
                data: lengths.map((length) => length.strokes ?? Number.NaN),
                color: themeColor('--color-cadence'),
              },
            ]
          : []),
      ],
      ...(hasTimes &&
        hasStrokes && {
          stackedTotal: t('activities.metrics.swolf'),
          yTitle: 'activities.lengths.swolfAxis',
        }),
      dividers: lengths.flatMap((length, index) =>
        index > 0 && length.lapNumber !== lengths[index - 1]?.lapNumber ? [index] : [],
      ),
      valueFormat: (value) => formatNumber(value),
      zoom: true,
    },
    stats,
  }
}
