import { computed, toValue } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ChartRenderOptions } from '@/composables/useChartProvider'
import type { TrainingLoadDay } from '@/features/training/types'

import TrainingLoadChart from '@/features/training/components/TrainingLoadChart.vue'
import { useMetricChart } from '@/composables/useMetricChart'

vi.mock('vue-i18n', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-i18n')>()),
  useI18n: () => ({ t: (key: string) => key, locale: computed(() => 'en') }),
}))
vi.mock('@/lib/themeColor', () => ({ themeColor: (token: string) => token }))
vi.mock('@/composables/useMetricChart', () => ({
  useMetricChart: vi.fn<typeof useMetricChart>(),
}))

afterEach(() => vi.clearAllMocks())

const days: TrainingLoadDay[] = [
  { date: '2026-03-01', load: 80, fitness: 2, fatigue: 11.4, form: 0 },
  { date: '2026-03-02', load: 0, fitness: 1.9, fatigue: 9.8, form: -9.4 },
]

const placeholder = '[data-slot="locked-placeholder"]'

/** Mounts the chart and returns the render options it handed to the provider lifecycle. */
function render(variant: 'curve' | 'daily'): ChartRenderOptions {
  mount(TrainingLoadChart, { props: { days, variant } })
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

  it('draws the daily load as bars', () => {
    const options = render('daily')

    expect(options.kind).toBe('bar')
    expect(options.series).toHaveLength(1)
    expect(options.series[0]!.data).toEqual([80, 0])
    expect(options.series[0]!.color).toBe('--color-effort')
    expect(options.valueFormat?.(12.34)).toBe('12.3')
  })

  it('draws no placeholder when the whole window is served', () => {
    const wrapper = mount(TrainingLoadChart, { props: { days, variant: 'curve' } })

    expect(wrapper.find(placeholder).exists()).toBe(false)
  })

  it.each(['curve', 'daily'] as const)(
    'gives the days left out of the %s chart their share of the width, before the days it draws',
    (variant) => {
      const wrapper = mount(TrainingLoadChart, { props: { days, variant, lockedDays: 6 } })

      const shape = wrapper.get(placeholder)
      expect(shape.attributes('style')).toContain('width: 75%')
      expect(shape.element.nextElementSibling).not.toBeNull()
      const options = toValue(vi.mocked(useMetricChart).mock.calls[0]![0]) as ChartRenderOptions
      expect(options.labels).toEqual(['Mar 1, 2026', 'Mar 2, 2026'])
    },
  )

  it('draws the same placeholder whatever the days are', () => {
    const shapeOf = (shown: TrainingLoadDay[]) =>
      mount(TrainingLoadChart, { props: { days: shown, variant: 'curve', lockedDays: 6 } })
        .get(`${placeholder} svg`)
        .html()

    expect(shapeOf(days)).toBe(shapeOf(days.map((day) => ({ ...day, load: 0, fitness: 0 }))))
  })
})
