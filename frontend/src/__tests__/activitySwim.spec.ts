import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import type { Activity, ActivityLap, ActivityLength } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import ActivityLapsTable from '@/features/activities/components/ActivityLapsTable.vue'
import ActivityMetricsGrid from '@/features/activities/components/ActivityMetricsGrid.vue'
import {
  averageSwolf,
  buildLengthsChart,
  summarizeLapSwims,
} from '@/features/activities/utils/swim'
import i18n from '@/i18n'

import { activityUuid, makeActivity } from './fixtures/activity'

const t = (key: string): string => i18n.global.t(key)

function makeLength(number: number, overrides: Partial<ActivityLength> = {}): ActivityLength {
  return {
    id: activityUuid(100 + number),
    number,
    lapNumber: 1,
    duration: 27.6,
    strokes: 14,
    swimStroke: 'freestyle',
    ...overrides,
  }
}

function makeLap(id: number, overrides: Partial<ActivityLap> = {}): ActivityLap {
  return {
    id: activityUuid(id),
    totalDistance: 50,
    totalElapsedTime: 60,
    totalTimerTime: 60,
    enhancedAvgPace: 1.1,
    enhancedAvgSpeed: 0.9,
    totalAscent: null,
    avgHeartRate: 130,
    avgCadence: 28,
    totalCycles: 28,
    intensity: null,
    ...overrides,
  }
}

describe('averageSwolf', () => {
  it('adds the seconds and the strokes of a length up', () => {
    const swim = { totalTimerTime: 264, totalCycles: 112, lengthCount: 6 }

    expect(averageSwolf(makeActivity(swim))).toBeCloseTo(62.67, 2)
    expect(averageSwolf(makeActivity({ ...swim, lengthCount: null }))).toBeNull()
  })
})

describe('summarizeLapSwims', () => {
  it('averages the lengths of each lap and calls several strokes mixed', () => {
    const laps = summarizeLapSwims([
      makeLength(1, { duration: 26 }),
      makeLength(2, { duration: 30 }),
      makeLength(3, { lapNumber: 3, swimStroke: 'backstroke' }),
      makeLength(4, { lapNumber: 3 }),
    ])

    expect([...laps.keys()]).toEqual([1, 3])
    expect(laps.get(1)).toEqual({ swolf: 42, stroke: 'freestyle' })
    expect(laps.get(3)?.stroke).toBe('mixed')
  })

  it('gives a lap no SWOLF when a length lacks its time or strokes, as in a drill', () => {
    const laps = summarizeLapSwims([
      makeLength(1),
      makeLength(2, { strokes: null, swimStroke: 'drill' }),
      makeLength(3, { lapNumber: 2, duration: null, swimStroke: null }),
    ])

    expect(laps.get(1)?.swolf).toBeNull()
    expect(laps.get(2)).toEqual({ swolf: null, stroke: null })
  })

  it('leaves out lengths that are in no lap', () => {
    expect(summarizeLapSwims([makeLength(1, { lapNumber: null })]).size).toBe(0)
  })
})

describe('buildLengthsChart', () => {
  function build(
    lengths: ActivityLength[],
    swim: Partial<Activity> = {},
    { laps = [], units = 'metric' }: { laps?: ActivityLap[]; units?: Units } = {},
  ) {
    const activity = makeActivity({ activityType: 'lap_swimming', swimStroke: null, ...swim })
    return buildLengthsChart(lengths, laps, activity, units, t)
  }

  it('stacks the seconds and the strokes of each length, so a bar is as high as its SWOLF', () => {
    const chart = build([makeLength(1), makeLength(2, { strokes: 15 })], {
      swimStroke: 'freestyle',
    })

    expect(chart?.render.kind).toBe('bar')
    expect(chart?.render.labels).toEqual(['1', '2'])
    expect(chart?.render.stackedTotal).toBe('SWOLF')
    expect(chart?.render.series.map(({ data }) => data)).toEqual([
      [27.6, 27.6],
      [14, 15],
    ])
    // 27.6 s reads as 28 s, which with its 14 strokes gives the 42 of the bar.
    expect(chart?.render.series[0]?.valueFormat?.(27.6)).toBe('00:28')
    expect(chart?.stats.map(({ value }) => value)).toEqual(['2', '29', '14.5', 'Freestyle'])
  })

  it('shows what is left when the owner hides the strokes or the time', () => {
    const times = build([makeLength(1, { strokes: null })])
    const strokes = build([makeLength(1, { duration: null })])

    expect(times?.render.series.map(({ label }) => label)).toEqual(['activities.metrics.time'])
    expect(times?.stats).toHaveLength(1)
    expect(strokes?.render.series.map(({ label }) => label)).toEqual(['activities.laps.strokes'])
    expect(times?.render.stackedTotal).toBeUndefined()
    expect(strokes?.render.stackedTotal).toBeUndefined()
  })

  it('counts the strokes per length over the lengths that have them, and leaves a gap for a drill', () => {
    const chart = build(
      [makeLength(1), makeLength(2, { strokes: null }), makeLength(3, { strokes: 16 })],
      { swimStroke: 'mixed' },
    )

    expect(chart?.render.series[1]?.data).toEqual([14, Number.NaN, 16])
    expect(chart?.stats.map(({ value }) => value)).toEqual(['3', '30', '15.0', 'Mixed'])
  })

  it('adds the pace to the time of a length, in the units of the viewer', () => {
    const paceOf = (poolLength: number | null, units: Units) =>
      build([makeLength(1)], { poolLength }, { units })?.render.series[0]?.valueFormat?.(27.6)

    expect(paceOf(25, 'metric')).toBe('00:28 (1:50 min/100m)')
    expect(paceOf(22.86, 'imperial')).toBe('00:28 (1:50 min/100yd)')
    expect(paceOf(null, 'metric')).toBe('00:28')
  })

  it('divides the lengths where a lap starts', () => {
    const lap = (number: number, lapNumber: number | null) => makeLength(number, { lapNumber })

    expect(build([lap(1, 1), lap(2, 1), lap(3, 3), lap(4, 5)])?.render.dividers).toEqual([2, 3])
    expect(build([lap(1, 1), lap(2, 1)])?.render.dividers).toEqual([])
    expect(build([lap(1, null), lap(2, null)])?.render.dividers).toEqual([])
  })

  it('names the height of the bars only when they stack the time and the strokes', () => {
    expect(build([makeLength(1)])?.render.yTitle).toBe('activities.lengths.swolfAxis')
    expect(build([makeLength(1, { strokes: null })])?.render.yTitle).toBeUndefined()
    expect(build([makeLength(1, { duration: null })])?.render.yTitle).toBeUndefined()
  })

  it('sums the rest laps up, and says nothing about rest without one', () => {
    const rest = (id: number, seconds: number) =>
      makeLap(id, { totalDistance: 0, totalElapsedTime: seconds })
    const restOf = (laps: ActivityLap[]) =>
      build([makeLength(1)], {}, { laps })?.stats.find(
        ({ labelKey }) => labelKey === 'activities.lengths.rest',
      )?.value

    expect(restOf([makeLap(1), rest(2, 51), makeLap(3), rest(4, 62)])).toBe('01:53')
    expect(restOf([makeLap(1), makeLap(2)])).toBeUndefined()
  })

  it('is absent without lengths or without anything to draw', () => {
    expect(build([])).toBeNull()
    expect(build([makeLength(1, { duration: null, strokes: null })])).toBeNull()
  })
})

describe('ActivityLapsTable of a pool swim', () => {
  const laps = [makeLap(1), makeLap(2, { totalDistance: 0, totalCycles: null }), makeLap(3)]

  function mountTable(lengths: ActivityLength[]) {
    const wrapper = mount(ActivityLapsTable, {
      props: {
        laps,
        lengths,
        activity: makeActivity({ activityType: 'lap_swimming' }),
        units: 'metric',
      },
      global: { plugins: [i18n] },
    })
    const headers = wrapper.findAll('th').map((cell) => cell.text())
    const column = (name: string) =>
      wrapper.findAll('tbody tr').map((row) => row.findAll('td')[headers.indexOf(name)]?.text())
    return { headers, column }
  }

  it('shows the SWOLF and the stroke of each lap, and nothing for a rest', () => {
    const { column } = mountTable([
      makeLength(1),
      makeLength(2, { lapNumber: 3, swimStroke: 'butterfly' }),
    ])

    expect(column('SWOLF')).toEqual(['42', '--', '42'])
    expect(column('Stroke')).toEqual(['Freestyle', '--', 'Butterfly'])
  })

  it('keeps the columns it had without lengths, and only the stroke when the SWOLF is hidden', () => {
    expect(mountTable([]).headers).toEqual([
      'Lap',
      'Distance',
      'Time',
      'Pace / Speed',
      'Stroke rate',
      'Strokes',
      'Heart rate',
    ])
    const { headers } = mountTable([makeLength(1, { strokes: null })])
    expect(headers).toContain('Stroke')
    expect(headers).not.toContain('SWOLF')
  })
})

describe('ActivityMetricsGrid of a pool swim', () => {
  it('names the pool under the SWOLF', () => {
    const wrapper = mount(ActivityMetricsGrid, {
      props: {
        activity: makeActivity({
          activityType: 'lap_swimming',
          totalTimerTime: 1957,
          totalCycles: 809,
          lengthCount: 71,
          poolLength: 25,
        }),
        units: 'metric',
        visibility: {
          pace: true,
          speed: true,
          hr: true,
          power: true,
          cadence: true,
          elevation: true,
        },
      },
      global: { plugins: [i18n] },
    })

    const pills = wrapper.findAll('[data-slot="metric-pill"]')
    expect(pills).toHaveLength(6)
    expect(pills[3]?.text()).toMatch(/SWOLF\s*39\s*25 m pool/)
  })
})
