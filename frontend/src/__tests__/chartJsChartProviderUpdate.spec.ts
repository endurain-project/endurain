import { describe, expect, it, vi } from 'vitest'

import { createChartJsChartProvider } from '@/providers/chartJsChartProvider'
import { sectionPlugin } from '@/providers/sectionPlugin'

type Options = { scales: { y: { ticks: { callback: (value: number) => string } } } }

const charts: Array<{ options: Options; draws: number }> = []

// jsdom has no canvas, so a stand-in keeps the configuration the provider writes.
vi.mock('chart.js', () => ({
  registerables: [],
  Chart: class {
    static register(): void {}
    data: unknown
    options: Options
    draws = 0
    constructor(_canvas: unknown, config: { data: unknown; options: Options }) {
      this.data = config.data
      this.options = config.options
      charts.push(this)
    }
    update(): void {}
    draw(): void {
      this.draws += 1
    }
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

describe('the shaded section of a chart', () => {
  it('is drawn between its x values, stays through an update and goes with null', () => {
    const instance = createChartJsChartProvider().mount(document.createElement('div'), {
      kind: 'line',
      series: [{ label: 'a', data: [1, 2] }],
      xValues: [0, 10],
    })
    const chart = charts[charts.length - 1]!
    /** The left edge and width of the areas drawn under the series. */
    const drawn = () => {
      const fillRect = vi.fn<(x: number, y: number, width: number, height: number) => void>()
      const ctx = { save() {}, beginPath() {}, rect() {}, clip() {}, restore() {}, fillRect }
      Object.assign(chart, {
        ctx,
        chartArea: { left: 0, top: 0, width: 100, height: 50 },
        scales: { x: { getPixelForValue: (value: number) => value * 10 } },
      })
      sectionPlugin.beforeDatasetsDraw?.(chart as never, { cancelable: true }, {})
      return fillRect.mock.calls.map(([x, , width]) => [x, width])
    }
    expect(drawn()).toEqual([])

    instance.highlight({ from: 2, to: 5 })
    expect(chart.draws).toBe(1)
    expect(drawn()).toEqual([
      [20, 30],
      [20, 1],
      [49, 1],
    ])

    instance.update({ kind: 'line', series: [{ label: 'a', data: [3, 4] }], xValues: [0, 10] })
    expect(drawn()).toHaveLength(3)

    instance.highlight(null)
    expect(drawn()).toEqual([])
  })
})
