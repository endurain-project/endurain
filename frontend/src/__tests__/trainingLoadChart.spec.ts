import { computed, toValue, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ChartLockedDays, ChartRenderOptions } from '@/composables/useChartProvider'
import type { TrainingLoadDay } from '@/features/training/types'

import TrainingLoadChart from '@/features/training/components/TrainingLoadChart.vue'
import { useMetricChart } from '@/composables/useMetricChart'
import { useTheme } from '@/composables/useTheme'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))
vi.mock('vue-i18n', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-i18n')>()),
  useI18n: () => ({ t: (key: string) => key, locale: computed(() => 'en') }),
}))
// Reads the class on the root, as the stylesheet does, so a colour read before it is set is stale.
vi.mock('@/lib/themeColor', () => ({
  themeColor: (token: string) =>
    document.documentElement.classList.contains('dark') ? `${token} (dark)` : token,
}))
vi.mock('@/composables/useMetricChart', () => ({
  useMetricChart: vi.fn<typeof useMetricChart>(),
}))

afterEach(() => {
  vi.clearAllMocks()
  useTheme().setTheme('light')
})

const days: TrainingLoadDay[] = [
  {
    date: '2026-03-01',
    load: 80,
    byType: [
      { activityType: 'yoga', load: 10 },
      { activityType: 'ride', load: 25 },
      { activityType: 'run', load: 30 },
      { activityType: 'trail_run', load: 15 },
    ],
    fitness: 2,
    fatigue: 11.4,
    form: 0,
  },
  { date: '2026-03-02', load: 0, byType: [], fitness: 1.9, fatigue: 9.8, form: -9.4 },
]

/** The same days with other loads, one list of activity types for each day. */
function withLoads(...byType: TrainingLoadDay['byType'][]): TrainingLoadDay[] {
  return days.map((day, index) => ({
    ...day,
    load: byType[index]!.reduce((sum, { load }) => sum + load, 0),
    byType: byType[index]!,
  }))
}

/** Mounts the chart and returns the render options it handed to the provider lifecycle. */
function render(
  variant: 'curve' | 'daily',
  locked?: ChartLockedDays,
  shown = days,
): ChartRenderOptions {
  mount(TrainingLoadChart, { props: { days: shown, variant, locked } })
  return toValue(vi.mocked(useMetricChart).mock.calls[0]![0]) as ChartRenderOptions
}

describe('TrainingLoadChart', () => {
  it('draws fitness, fatigue and form as lines in token colours', () => {
    const options = render('curve')

    expect(options.kind).toBe('line')
    expect(options.labels).toEqual(['Mar 1, 2026', 'Mar 2, 2026'])
    expect(options.series.map((series) => series.label)).toEqual([
      'training.load.fitness',
      'training.load.fatigue',
      'training.load.form',
    ])
    expect(options.series.map((series) => series.data)).toEqual([
      [2, 1.9],
      [11.4, 9.8],
      [0, -9.4],
    ])
    expect(options.series.map((series) => series.color)).toEqual([
      '--color-brand-mid',
      '--color-hr',
      '--color-info',
    ])
  })

  it('stacks the daily load in a bar per sport, in badge order and series colours', () => {
    const options = render('daily')

    expect(options.kind).toBe('bar')
    expect(options.series).toEqual([
      {
        label: 'activities.globalMap.legend.running',
        data: [45, 0],
        color: '--chart-sport-running',
      },
      {
        label: 'activities.globalMap.legend.cycling',
        data: [25, 0],
        color: '--chart-sport-cycling',
      },
      {
        label: 'activities.globalMap.legend.other',
        data: [10, 0],
        color: '--chart-sport-other',
      },
    ])
    expect(options.stackedTotal).toBe('training.load.dailyLoad')
    expect(options.valueFormat?.(12.34)).toBe('12.3')
  })

  it('reads the sport colours again when the theme switches, without a remount', () => {
    mount(TrainingLoadChart, { props: { days, variant: 'daily' } })
    const handedOn = vi.mocked(useMetricChart).mock.calls[0]![0]
    const colors = () =>
      (toValue(handedOn) as ChartRenderOptions).series.map((series) => series.color)
    expect(colors()).toEqual([
      '--chart-sport-running',
      '--chart-sport-cycling',
      '--chart-sport-other',
    ])

    useTheme().setTheme('dark')

    expect(colors()).toEqual([
      '--chart-sport-running (dark)',
      '--chart-sport-cycling (dark)',
      '--chart-sport-other (dark)',
    ])
    expect(useMetricChart).toHaveBeenCalledOnce()
  })

  it('draws a sport whose only load is late in the window', () => {
    const options = render(
      'daily',
      undefined,
      withLoads([{ activityType: 'run', load: 30 }], [{ activityType: 'lap_swimming', load: 20 }]),
    )

    expect(options.series.map(({ label, data }) => [label, data])).toEqual([
      ['activities.globalMap.legend.running', [30, 0]],
      ['activities.globalMap.legend.swimming', [0, 20]],
    ])
  })

  it('draws a window of one sport in its colour, without a sum that repeats it', () => {
    const options = render(
      'daily',
      undefined,
      withLoads(
        [
          { activityType: 'hike', load: 40 },
          { activityType: 'ride', load: 0 },
        ],
        [{ activityType: 'walk', load: 12 }],
      ),
    )

    expect(options.series).toEqual([
      {
        label: 'activities.globalMap.legend.hiking',
        data: [40, 12],
        color: '--chart-sport-hiking',
      },
    ])
    expect(options.stackedTotal).toBeUndefined()
  })

  it('keeps one series of zeros when no day has a load, for the axes and the days left out', () => {
    const locked = { share: 0.75, message: 'The last 2 days' }
    const options = render('daily', locked, withLoads([], []))

    expect(options.series).toEqual([
      { label: 'training.load.dailyLoad', data: [0, 0], color: '--color-effort' },
    ])
    expect(options.stackedTotal).toBeUndefined()
    expect(options.locked).toEqual(locked)
  })

  it('keeps one series when no day is served', () => {
    const options = render('daily', { share: 1, message: 'None' }, [])

    expect(options.series.map((series) => series.data)).toEqual([[]])
  })

  it.each(['curve', 'daily'] as const)('hands on what the %s chart leaves out', (variant) => {
    const locked = { share: 0.75, message: 'The last 2 days' }

    expect(render(variant, locked).locked).toEqual(locked)
  })

  it('stacks the days that are sent when others are left out', () => {
    const options = render('daily', { share: 0.75, message: 'The last 2 days' })

    expect(options.series.map((series) => series.data)).toEqual([
      [45, 0],
      [25, 0],
      [10, 0],
    ])
    expect(options.stackedTotal).toBe('training.load.dailyLoad')
  })
})
