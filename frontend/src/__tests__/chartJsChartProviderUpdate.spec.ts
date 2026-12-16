import { describe, expect, it, vi } from 'vitest'

import { createChartJsChartProvider } from '@/providers/chartJsChartProvider'

type Options = { scales: { y: { ticks: { callback: (value: number) => string } } } }

const charts: Array<{ options: Options }> = []

// jsdom has no canvas, so a stand-in keeps the configuration the provider writes.
vi.mock('chart.js', () => ({
  registerables: [],
  Chart: class {
    static register(): void {}
    data: unknown
    options: Options
    constructor(_canvas: unknown, config: { data: unknown; options: Options }) {
      this.data = config.data
      this.options = config.options
      charts.push(this)
    }
    update(): void {}
    destroy(): void {}
  },
}))
vi.mock('chartjs-plugin-zoom', () => ({ default: {} }))

describe('updating a chart', () => {
  it('takes the formatters of the new options', () => {
    const options = (unit: string) => ({
      kind: 'line' as const,
      series: [{ label: 'a', data: [1] }],
      valueFormat: (value: number) => `${value} ${unit}`,
    })
    const instance = createChartJsChartProvider().mount(
      document.createElement('div'),
      options('km'),
    )

    instance.update(options('mi'))

    expect(charts[0]?.options.scales.y.ticks.callback(1)).toBe('1 mi')
  })
})
