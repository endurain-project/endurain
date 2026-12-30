import { describe, expect, it } from 'vitest'

import type { ActivityStreams } from '@/features/activities/types'
import type { UnitKey } from '@/i18n'

import {
  buildStreamChart,
  buildStreamCharts,
  chartBases,
  chartSection,
  extractTrackPoints,
  isMetricRelevantForType,
  METRIC_PRIVACY_FIELD,
  sectionEnd,
  sectionPoints,
} from '@/features/activities/utils/streams'

import { makeActivity } from './fixtures/activity'

/** Resolves a unit key to itself; every tested key reads the same in English. */
function unitLabel(unit: UnitKey): string {
  return unit
}

/** Builds a samples fixture: unset channels are null and the offsets are one second apart. */
function samples(channels: Partial<ActivityStreams>): ActivityStreams {
  const length = Object.values(channels).find((value) => Array.isArray(value))?.length ?? 0
  return {
    offsetsMs: Array.from({ length }, (_, index) => index * 1000),
    latitude: null,
    longitude: null,
    elevation: null,
    heartRate: null,
    power: null,
    cadence: null,
    speed: null,
    pace: null,
    temperature: null,
    distance: null,
    hrZones: null,
    powerZones: null,
    paceZones: null,
    decouplingPercent: null,
    ...channels,
  }
}

describe('buildStreamChart', () => {
  it('builds a heart-rate line chart with formatting, zoom and stats', () => {
    const chart = buildStreamChart(
      samples({ heartRate: [120, 130] }),
      'hr',
      makeActivity({ activityType: 'run', distance: 10000 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(chart).not.toBeNull()
    expect(chart?.metric).toBe('hr')
    expect(chart?.titleKey).toBe('activities.streams.heartRate')
    expect(chart?.render.kind).toBe('line')
    expect(chart?.render.invertY).toBeFalsy()
    expect(chart?.render.zoom).toBe(true)
    expect(chart?.render.series[0]?.data).toEqual([120, 130])
    expect(chart?.render.valueFormat?.(120.6)).toBe('121 bpm')
    // Aggregate stats are shown beneath the chart.
    expect(chart?.stats).toEqual([
      { labelKey: 'activities.metrics.avgHr', value: '150', unit: 'bpm' },
      { labelKey: 'activities.metrics.maxHr', value: '175', unit: 'bpm' },
    ])
  })

  it('adds the aerobic decoupling, with what it means, to the heart-rate stats', () => {
    const decoupling = (percent: number | null) =>
      buildStreamChart(
        samples({ heartRate: [120, 130], decouplingPercent: percent }),
        'hr',
        makeActivity(),
        'metric',
        unitLabel,
        'time',
      )?.stats.find((stat) => stat.labelKey === 'activities.metrics.decoupling')

    expect(decoupling(4.76)).toEqual({
      labelKey: 'activities.metrics.decoupling',
      value: '4.8%',
      unit: null,
      hintKey: 'activities.metrics.decouplingHint',
    })
    expect(decoupling(-3.2)?.value).toBe('-3.2%')
    expect(decoupling(-0.01)?.value).toBe('0.0%')
    expect(decoupling(0)?.value).toBe('0.0%')
    expect(decoupling(null)).toBeUndefined()
  })

  it('adds the variability index and the efficiency factor to the power stats', () => {
    const chart = buildStreamChart(
      samples({ power: [200, 220] }),
      'power',
      makeActivity({ averagePower: 200, maxPower: 400, normalizedPower: 210, averageHr: 140 }),
      'metric',
      unitLabel,
      'time',
    )

    expect(chart?.stats.slice(3)).toEqual([
      { labelKey: 'activities.metrics.variabilityIndex', value: '1.05', unit: null },
      { labelKey: 'activities.metrics.efficiencyFactor', value: '1.50', unit: null },
    ])
  })

  it.each([
    [{ normalizedPower: null, averagePower: 200, averageHr: 140 }, []],
    [{ normalizedPower: 210, averagePower: null, averageHr: 140 }, ['efficiencyFactor']],
    [{ normalizedPower: 210, averagePower: 200, averageHr: null }, ['variabilityIndex']],
    [{ normalizedPower: 0, averagePower: 0, averageHr: 0 }, []],
  ])('leaves out a power ratio without both of its values: %o', (values, shown) => {
    const chart = buildStreamChart(
      samples({ power: [200, 220] }),
      'power',
      makeActivity(values),
      'metric',
      unitLabel,
      'time',
    )
    const labels = chart?.stats.map((stat) => stat.labelKey.replace('activities.metrics.', ''))

    expect(
      labels?.filter((label) => ['variabilityIndex', 'efficiencyFactor'].includes(label)),
    ).toEqual(shown)
  })

  it('renders every unit through the supplied resolver', () => {
    const resolve = (unit: UnitKey): string => `<${unit}>`
    const chart = buildStreamChart(
      samples({ heartRate: [120, 130] }),
      'hr',
      makeActivity({ activityType: 'run', distance: 10000 }),
      'imperial',
      resolve,
      'time',
    )
    expect(chart?.render.valueFormat?.(120)).toBe('120 <bpm>')
    const temperature = buildStreamChart(
      samples({ temperature: [20] }),
      'temperature',
      makeActivity({ activityType: 'run', distance: 1000 }),
      'metric',
      resolve,
      'time',
    )
    expect(temperature?.render.valueFormat?.(21.5)).toBe('21.5 <celsius>')
  })

  it('adds elapsed time to the pace stats only when it differs from the timer time', () => {
    const paceStream = samples({ pace: [0.3] })
    const withStops = buildStreamChart(
      paceStream,
      'pace',
      makeActivity({ activityType: 'run', totalTimerTime: 3500, totalElapsedTime: 3600 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(withStops?.stats.map((stat) => stat.labelKey)).toEqual([
      'activities.metrics.avgPace',
      'activities.metrics.elapsedTime',
    ])
    expect(withStops?.stats[1]?.value).toBe('1:00:00')

    const noStops = buildStreamChart(
      paceStream,
      'pace',
      makeActivity({ activityType: 'run', totalTimerTime: 3600, totalElapsedTime: 3600 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(noStops?.stats.map((stat) => stat.labelKey)).toEqual(['activities.metrics.avgPace'])
  })

  it('adds elapsed time to the speed stats when it differs from the timer time', () => {
    const chart = buildStreamChart(
      samples({ speed: [8] }),
      'velocity',
      makeActivity({
        activityType: 'ride',
        averageSpeed: 8,
        totalTimerTime: 3500,
        totalElapsedTime: 3600,
      }),
      'metric',
      unitLabel,
      'time',
    )
    expect(chart?.stats.map((stat) => stat.labelKey)).toEqual([
      'activities.metrics.avgSpeed',
      'activities.metrics.elapsedTime',
    ])
  })

  it('renders elevation as a line (consistent fill) and converts to feet', () => {
    const metric = buildStreamChart(
      samples({ elevation: [100, 200] }),
      'elevation',
      makeActivity({ activityType: 'run', distance: 1000 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(metric?.render.kind).toBe('line')
    expect(metric?.render.series[0]?.data).toEqual([100, 200])

    const imperial = buildStreamChart(
      samples({ elevation: [100] }),
      'elevation',
      makeActivity({ activityType: 'run', distance: 1000 }),
      'imperial',
      unitLabel,
      'time',
    )
    expect(imperial?.render.series[0]?.data[0]).toBeCloseTo(328.084)
  })

  it('plots pace on a normal (non-inverted) axis and drops outlier samples', () => {
    // 0.3 s/m → 300 s/km (kept); 2.0 s/m → 2000 s/km exceeds the 1200 s threshold.
    const chart = buildStreamChart(
      samples({ pace: [0.3, 2.0] }),
      'pace',
      makeActivity({ activityType: 'run', distance: 1000 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(chart?.metric).toBe('pace')
    expect(chart?.render.invertY).toBeFalsy()
    const data = chart?.render.series[0]?.data ?? []
    expect(data[0]).toBeCloseTo(300)
    expect(Number.isNaN(data[1])).toBe(true)
    expect(chart?.render.valueFormat?.(300)).toBe('5:00')
  })

  it('plots stored cadence as-is (backend already normalizes running to SPM)', () => {
    const chart = buildStreamChart(
      samples({ cadence: [170] }),
      'cadence',
      makeActivity({ activityType: 'run' }),
      'metric',
      unitLabel,
      'time',
    )
    expect(chart?.render.series[0]?.data).toEqual([170])
    expect(chart?.render.valueFormat?.(170)).toBe('170 spm')
  })

  it('returns null for a null, empty or all-missing channel', () => {
    expect(
      buildStreamChart(samples({}), 'hr', makeActivity(), 'metric', unitLabel, 'time'),
    ).toBeNull()
    expect(
      buildStreamChart(
        samples({ heartRate: [] }),
        'hr',
        makeActivity(),
        'metric',
        unitLabel,
        'time',
      ),
    ).toBeNull()
    expect(
      buildStreamChart(
        samples({ heartRate: [null, null] }),
        'hr',
        makeActivity(),
        'metric',
        unitLabel,
        'time',
      ),
    ).toBeNull()
  })

  it('joins the samples of a channel recorded less often than the timeline into one line', () => {
    // Heart rate every 5 s on a 1 s timeline, as an Apple Watch records it.
    const chart = buildStreamChart(
      samples({ heartRate: [120, null, null, null, null, 130, null, null, null, null, 140] }),
      'hr',
      makeActivity({ activityType: 'walk', distance: 1000 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(chart?.render.series[0]?.data).toEqual([120, 130, 140])
    expect(chart?.render.xValues).toEqual([0, 5 / 60, 10 / 60])
  })

  it('breaks the line where two samples are far apart for the channel', () => {
    // Every 5 s, then a minute without heart rate: the gap is more than three times the spacing.
    const offsetsMs = [0, 5_000, 10_000, 70_000, 75_000]
    const chart = buildStreamChart(
      { ...samples({ heartRate: [120, 125, 130, 140, 145] }), offsetsMs },
      'hr',
      makeActivity({ activityType: 'walk', distance: 1000 }),
      'metric',
      unitLabel,
      'time',
    )
    const data = chart?.render.series[0]?.data ?? []
    expect(data).toHaveLength(6)
    expect(data.slice(0, 3)).toEqual([120, 125, 130])
    expect(Number.isNaN(data[3])).toBe(true)
    expect(data.slice(4)).toEqual([140, 145])
    expect(chart?.render.xValues).toEqual([0, 5 / 60, 10 / 60, 70 / 60, 70 / 60, 75 / 60])
  })

  it('takes the mean of the two middle spacings as the median of an even count', () => {
    // Spacings 1, 1, 20 and 50 s: the median is 10.5 s, so the line breaks past 31.5 s.
    const offsetsMs = [0, 1_000, 2_000, 22_000, 72_000]
    const chart = buildStreamChart(
      { ...samples({ heartRate: [120, 121, 122, 123, 124] }), offsetsMs },
      'hr',
      makeActivity({ activityType: 'walk', distance: 1000 }),
      'metric',
      unitLabel,
      'time',
    )
    const data = chart?.render.series[0]?.data ?? []
    expect(data.slice(0, 4)).toEqual([120, 121, 122, 123])
    expect(Number.isNaN(data[4])).toBe(true)
    expect(data[5]).toBe(124)
  })

  it('keeps a short dropout of a channel sampled every second joined', () => {
    const offsetsMs = [0, 1_000, 2_000, 8_000, 9_000, 30_000]
    const chart = buildStreamChart(
      { ...samples({ heartRate: [120, 121, 122, 123, 124, 125] }), offsetsMs },
      'hr',
      makeActivity({ activityType: 'run', distance: 1000 }),
      'metric',
      unitLabel,
      'time',
    )
    const data = chart?.render.series[0]?.data ?? []
    // The 6 s dropout stays joined; the 21 s one breaks the line.
    expect(data.slice(0, 5)).toEqual([120, 121, 122, 123, 124])
    expect(Number.isNaN(data[5])).toBe(true)
    expect(data[6]).toBe(125)
  })
})

describe('the stream chart x-axis', () => {
  it('plots the distance channel in kilometres, titled and formatted, leaving out a sample without one', () => {
    const chart = buildStreamChart(
      samples({ heartRate: [120, 130, 125], distance: [0, 1500, null] }),
      'hr',
      makeActivity({ activityType: 'run' }),
      'metric',
      unitLabel,
      'distance',
    )
    expect(chart?.render.xValues).toEqual([0, 1.5])
    expect(chart?.render.series[0]?.data).toEqual([120, 130])
    expect(chart?.render.xUnit).toBe('km')
    expect(chart?.render.xTitle).toBe('activities.streams.basisDistance')
    expect(chart?.render.xFormat?.(1.5)).toBe('1.5')
    expect(chart?.render.xFormat?.(2.345)).toBe('2.35')
  })

  it('plots the distance in miles for imperial units and in metres for a swim', () => {
    const resolve = (unit: UnitKey): string => `<${unit}>`
    const imperial = buildStreamChart(
      samples({ heartRate: [120, 130], distance: [0, 1609.34] }),
      'hr',
      makeActivity({ activityType: 'run' }),
      'imperial',
      resolve,
      'distance',
    )
    expect(imperial?.render.xValues?.[1]).toBeCloseTo(1)
    expect(imperial?.render.xUnit).toBe('<mi>')

    const swim = buildStreamChart(
      samples({ heartRate: [120, 130], distance: [0, 25] }),
      'hr',
      makeActivity({ activityType: 'lap_swimming' }),
      'metric',
      resolve,
      'distance',
    )
    expect(swim?.render.xValues).toEqual([0, 25])
    expect(swim?.render.xUnit).toBe('<m>')
    expect(swim?.render.xFormat?.(25)).toBe('25')
  })

  it('plots time in minutes from each sample offset and formats it as a duration', () => {
    const chart = buildStreamChart(
      { ...samples({ heartRate: [120, 140, 130] }), offsetsMs: [0, 90_000, 3_600_000] },
      'hr',
      makeActivity({ activityType: 'strength_training', distance: 0 }),
      'metric',
      unitLabel,
      'time',
    )
    expect(chart?.render.xValues).toEqual([0, 1.5, 60])
    expect(chart?.render.xUnit).toBe('')
    expect(chart?.render.xTitle).toBe('activities.streams.basisTime')
    expect(chart?.render.xFormat?.(1.5)).toBe('01:30')
    expect(chart?.render.xFormat?.(60)).toBe('1:00:00')
  })
})

describe('chartBases', () => {
  it('offers distance and time when the distance channel covers ground', () => {
    expect(chartBases(samples({ heartRate: [120, 130], distance: [0, 10] }))).toEqual([
      'distance',
      'time',
    ])
  })

  it('offers only time without a distance channel or when it covers none', () => {
    expect(chartBases(samples({ heartRate: [120, 130] }))).toEqual(['time'])
    expect(chartBases(samples({ heartRate: [120, 130], distance: [0, null] }))).toEqual(['time'])
  })
})

describe('isMetricRelevantForType', () => {
  it('shows pace for running and speed for cycling', () => {
    expect(isMetricRelevantForType('pace', 'run')).toBe(true)
    expect(isMetricRelevantForType('velocity', 'run')).toBe(false)
    expect(isMetricRelevantForType('pace', 'ride')).toBe(false)
    expect(isMetricRelevantForType('velocity', 'ride')).toBe(true)
  })

  it.each([
    'lap_swimming',
    'rowing',
    'kayaking',
    'stand_up_paddling',
    'surf',
    'sailing',
    'windsurf',
    'kitesurf',
  ] as const)('hides elevation for %s', (activityType) => {
    expect(isMetricRelevantForType('elevation', activityType)).toBe(false)
  })

  it('shows elevation on land and always-relevant metrics everywhere', () => {
    expect(isMetricRelevantForType('elevation', 'run')).toBe(true)
    expect(isMetricRelevantForType('hr', 'run')).toBe(true)
    expect(isMetricRelevantForType('temperature', 'lap_swimming')).toBe(true)
  })
})

describe('buildStreamCharts', () => {
  it('filters by visibility and type relevance, in display order (running)', () => {
    const data = samples({
      heartRate: [120],
      elevation: [10],
      speed: [5],
      pace: [0.3],
    })
    // Running: velocity is not type-relevant; hr is hidden by the predicate.
    const charts = buildStreamCharts(
      data,
      makeActivity({ activityType: 'run' }),
      'metric',
      unitLabel,
      (metric) => metric !== 'hr',
      'time',
    )
    expect(charts.map((chart) => chart.metric)).toEqual(['pace', 'elevation'])
  })

  it('shows speed (not pace) for cycling', () => {
    const charts = buildStreamCharts(
      samples({ speed: [8], pace: [0.3] }),
      makeActivity({ activityType: 'ride', averageSpeed: 8 }),
      'metric',
      unitLabel,
      () => true,
      'time',
    )
    expect(charts.map((chart) => chart.metric)).toEqual(['velocity'])
  })

  it('gives no chart for a null channel', () => {
    const charts = buildStreamCharts(
      samples({ heartRate: [120], power: null }),
      makeActivity({ activityType: 'ride' }),
      'metric',
      unitLabel,
      () => true,
      'time',
    )
    expect(charts.map((chart) => chart.metric)).toEqual(['hr'])
  })
})

describe('extractTrackPoints', () => {
  it('builds the track from the latitude and longitude channels (longitude becomes lng)', () => {
    expect(
      extractTrackPoints(
        samples({
          latitude: [1, 3],
          longitude: [2, 4],
        }),
      ),
    ).toEqual([
      { lat: 1, lng: 2 },
      { lat: 3, lng: 4 },
    ])
  })

  it('skips samples without a full position', () => {
    expect(
      extractTrackPoints(
        samples({
          latitude: [1, null, 5, 7],
          longitude: [2, 4, null, 8],
        }),
      ),
    ).toEqual([
      { lat: 1, lng: 2 },
      { lat: 7, lng: 8 },
    ])
  })

  it('returns an empty array when there are no coordinates or no streams', () => {
    expect(extractTrackPoints(samples({ heartRate: [100] }))).toEqual([])
    expect(extractTrackPoints(null)).toEqual([])
    expect(extractTrackPoints(undefined)).toEqual([])
  })
})

describe('METRIC_PRIVACY_FIELD', () => {
  it('maps metrics to their privacy flags and leaves temperature ungated', () => {
    expect(METRIC_PRIVACY_FIELD.hr).toBe('hideHr')
    expect(METRIC_PRIVACY_FIELD.velocity).toBe('hideSpeed')
    expect(METRIC_PRIVACY_FIELD.temperature).toBeNull()
  })
})

describe('a section of the samples', () => {
  /** Six samples, one second apart; the third has no position and no distance. */
  const streams = samples({
    latitude: [0, 1, null, 3, 4, 5],
    longitude: [0, 0, null, 0, 0, 0],
    distance: [0, 10, null, 30, 40, 50],
  })
  const section = (startSeconds: number, endSeconds: number) => ({ startSeconds, endSeconds })

  it('holds the positions between its ends', () => {
    expect(sectionPoints(streams, section(0.5, 4)).map((point) => point.lat)).toEqual([1, 3, 4])
    expect(sectionPoints(samples({ heartRate: [1, 2] }), section(0, 1))).toEqual([])
  })

  it('ends at the sample closest to its end that has a position', () => {
    expect(sectionEnd(streams, section(1, 4.2))).toEqual({ lat: 4, lng: 0 })
    // Two seconds has no position, and the samples around it are as close: the earlier is taken.
    expect(sectionEnd(streams, section(0, 2))).toEqual({ lat: 1, lng: 0 })
    expect(sectionEnd(samples({ heartRate: [1, 2] }), section(0, 1))).toBeNull()
  })

  it('lies on the axis the charts are plotted on', () => {
    const on = (basis: 'distance' | 'time', units: 'metric' | 'imperial' = 'metric') =>
      chartSection(streams, section(1, 4.2), basis, 'run', units)

    expect(on('time')).toEqual({ from: 1 / 60, to: 4 / 60 })
    expect(on('distance')).toEqual({ from: 0.01, to: 0.04 })
    expect(on('distance', 'imperial')?.to).toBeCloseTo(0.0249, 4)
    expect(chartSection(samples({}), section(0, 1), 'time', 'run', 'metric')).toBeNull()
  })
})
