import { describe, expect, it } from 'vitest'

import {
  type ChartRenderOptions,
  setChartProvider,
  useChartProvider,
} from '@/composables/useChartProvider'
import {
  buildChartConfiguration,
  createChartJsChartProvider,
  DEFAULT_CHART_PALETTE,
} from '@/providers/chartJsChartProvider'

describe('buildChartConfiguration', () => {
  it('maps a line chart with smoothing and a flat translucent fill', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      labels: ['a', 'b'],
      series: [{ label: 'Pace', data: [1, 2] }],
    })

    expect(config.type).toBe('line')
    expect(config.data.labels).toEqual(['a', 'b'])

    const dataset = config.data.datasets[0] as Record<string, unknown> | undefined
    expect(dataset?.label).toBe('Pace')
    expect(dataset?.data).toEqual([1, 2])
    expect(dataset?.fill).toBe(true)
    // Flat translucent fill (not a gradient), per the design system.
    expect(dataset?.backgroundColor).toBe('rgba(29, 158, 117, 0.15)')
    expect(dataset?.tension).toBe(0.3)
  })

  it('marks a point no line segment reaches, which would otherwise draw nothing', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      series: [
        { label: 'One', data: [4] },
        { label: 'Two', data: [4, 5] },
        // 3 sits between two breaks and 6 after one; both are cut off from any neighbour.
        { label: 'Gaps', data: [1, 2, Number.NaN, 3, Number.NaN, 4, 5, Number.NaN, 6] },
      ],
    })

    const datasets = config.data.datasets as unknown as Record<string, unknown>[]
    expect(datasets[0]?.pointRadius).toEqual([4])
    expect(datasets[1]?.pointRadius).toEqual([0, 0])
    expect(datasets[2]?.pointRadius).toEqual([0, 0, 0, 4, 0, 0, 0, 0, 4])
  })

  describe('with days the server does not send', () => {
    const chart = (share?: number) =>
      buildChartConfiguration({
        kind: 'line',
        labels: ['a', 'b', 'c', 'd'],
        series: [
          { label: 'Weight', data: [71, 72, 73, 74] },
          { label: 'Target', data: [70, 70, 70, 70], dashed: true },
        ],
        locked: share === undefined ? undefined : { share, message: 'The last 4 days' },
      })

    it('keeps them on the same axis, before the days it draws and without a value', () => {
      const { data, options } = chart(1 / 3)

      expect(data.labels).toEqual(['', '', 'a', 'b', 'c', 'd'])
      expect(data.datasets[0]!.data).toEqual([Number.NaN, Number.NaN, 71, 72, 73, 74])
      expect(options?.plugins?.lockedDays).toEqual({ slots: 2, message: 'The last 4 days' })
    })

    it('draws a reference line across them', () => {
      expect(chart(1 / 3).data.datasets[1]!.data).toEqual([70, 70, 70, 70, 70, 70])
    })

    it('gives them at most half of the width, so the days it draws stay readable', () => {
      expect(chart(0.9).data.labels).toHaveLength(8)
      expect(chart(1).data.labels).toHaveLength(8)
    })

    it('gives them at least a third of the width, so the message fits', () => {
      expect(chart(0.01).data.labels).toHaveLength(6)
    })

    it('adds nothing when every day is sent', () => {
      expect(chart().data.labels).toEqual(['a', 'b', 'c', 'd'])
      expect(chart().options?.plugins?.lockedDays).toEqual({ slots: 0, message: '' })
    })
  })

  it('marks a point whose neighbours have no x position', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      series: [{ label: 'HR', data: [120, 130, 140] }],
      xValues: [0, Number.NaN, 2],
    })

    const datasets = config.data.datasets as unknown as Record<string, unknown>[]
    expect(datasets[0]?.pointRadius).toEqual([4, 0, 4])
  })

  it('fills the area for area charts while staying a line type', () => {
    const config = buildChartConfiguration({
      kind: 'area',
      series: [{ label: 'Elevation', data: [3] }],
    })

    expect(config.type).toBe('line')
    const dataset = config.data.datasets[0] as Record<string, unknown> | undefined
    expect(dataset?.fill).toBe(true)
  })

  it('maps bar charts to the bar type', () => {
    const config = buildChartConfiguration({
      kind: 'bar',
      series: [{ label: 'Count', data: [5] }],
    })

    expect(config.type).toBe('bar')
  })

  it('renders a dashed series as a dashed line overlay regardless of chart kind', () => {
    const config = buildChartConfiguration({
      kind: 'bar',
      series: [
        { label: 'Count', data: [1, 2] },
        { label: 'Target', data: [3, 3], dashed: true },
      ],
    })

    expect(config.type).toBe('bar')
    const datasets = config.data.datasets as unknown as Record<string, unknown>[]
    // The data series keeps the chart's bar geometry (no explicit per-dataset type).
    expect(datasets[0]?.type).toBeUndefined()
    // The dashed target is overlaid as a line with a dash pattern and no fill.
    expect(datasets[1]?.type).toBe('line')
    expect(datasets[1]?.borderDash).toEqual([6, 6])
    expect(datasets[1]?.fill).toBe(false)
    expect(datasets[1]?.pointRadius).toEqual([0, 0])
  })

  it('assigns palette colours by series index and honours explicit colours', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      series: [
        { label: 'A', data: [1] },
        { label: 'B', data: [2], color: '#abcdef' },
      ],
    })

    const datasets = config.data.datasets as unknown as Record<string, unknown>[]
    expect(datasets[0]?.borderColor).toBe(DEFAULT_CHART_PALETTE[0])
    expect(datasets[1]?.borderColor).toBe('#abcdef')
  })

  it('defaults labels to an empty array when omitted', () => {
    const config = buildChartConfiguration({ kind: 'line', series: [] })
    expect(config.data.labels).toEqual([])
  })

  it('shows the legend only for multi-series charts', () => {
    const single = buildChartConfiguration({
      kind: 'line',
      series: [{ label: 'A', data: [1] }],
    })
    const multi = buildChartConfiguration({
      kind: 'line',
      series: [
        { label: 'A', data: [1] },
        { label: 'B', data: [2] },
      ],
    })

    expect(single.options?.plugins?.legend?.display).toBe(false)
    expect(multi.options?.plugins?.legend?.display).toBe(true)
  })

  it('applies the value formatter to y-axis ticks and inverts the axis when requested', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      series: [{ label: 'HR', data: [1] }],
      valueFormat: (value) => `${value} bpm`,
      invertY: true,
    })

    const y = config.options?.scales?.y as Record<string, unknown> | undefined
    expect(y?.reverse).toBe(true)
    const ticks = y?.ticks as { callback?: (value: number) => string } | undefined
    expect(ticks?.callback?.(120)).toBe('120 bpm')
  })

  it('appends the x-axis unit to the tooltip title', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      series: [{ label: 'HR', data: [1] }],
      labels: ['0.7'],
      xUnit: 'km',
    })
    const tooltip = config.options?.plugins?.tooltip as
      { callbacks?: { title?: (items: { label: string }[]) => string } } | undefined
    expect(tooltip?.callbacks?.title?.([{ label: '0.7' }])).toBe('0.7 km')
  })

  it('plots numeric x values on a titled linear axis that spans the data', () => {
    const config = buildChartConfiguration({
      kind: 'line',
      series: [{ label: 'HR', data: [120, 130, 125] }],
      xValues: [0, 1.5, Number.NaN],
      xTitle: 'Distance (km)',
      xUnit: 'km',
      xFormat: (value) => `${value}!`,
    })

    expect(config.data.labels).toBeUndefined()
    expect(config.data.datasets[0]?.data).toEqual([
      { x: 0, y: 120 },
      { x: 1.5, y: 130 },
      { x: Number.NaN, y: 125 },
    ])
    const x = config.options?.scales?.x as Record<string, unknown> | undefined
    expect(x?.type).toBe('linear')
    expect(x?.bounds).toBe('data')
    expect(x?.title).toEqual({ display: true, text: 'Distance (km)' })
    const ticks = x?.ticks as { callback?: (value: number) => string } | undefined
    expect(ticks?.callback?.(1.5)).toBe('1.5!')
    const tooltip = config.options?.plugins?.tooltip as
      { callbacks?: { title?: (items: { parsed: { x: number } }[]) => string } } | undefined
    expect(tooltip?.callbacks?.title?.([{ parsed: { x: 1.5 } }])).toBe('1.5! km')
  })

  describe('x-axis bound ticks', () => {
    /** Runs the linear x scale's `afterBuildTicks` over ticks at the given values. */
    function thin(values: number[]): number[] {
      const config = buildChartConfiguration({
        kind: 'line',
        series: [{ label: 'HR', data: values }],
        xValues: values,
      })
      const x = config.options?.scales?.x as
        { afterBuildTicks?: (scale: { ticks: { value: number }[] }) => void } | undefined
      const scale = { ticks: values.map((value) => ({ value })) }
      x?.afterBuildTicks?.(scale)
      return scale.ticks.map((tick) => tick.value)
    }

    it('drops the round tick crowding the end label and keeps the end', () => {
      expect(thin([0, 10, 20, 30, 40, 50, 60, 62])).toEqual([0, 10, 20, 30, 40, 50, 62])
    })

    it('drops the round tick crowding the start label and keeps the start', () => {
      expect(thin([3, 5, 15, 25, 35])).toEqual([3, 15, 25, 35])
    })

    it('keeps ticks that are a fair distance from the bounds', () => {
      expect(thin([0, 10, 20, 30, 35])).toEqual([0, 10, 20, 30, 35])
    })

    it('leaves fewer than three ticks alone', () => {
      expect(thin([0, 1])).toEqual([0, 1])
    })
  })

  it('leaves a category axis untitled without a title', () => {
    const config = buildChartConfiguration({
      kind: 'bar',
      labels: ['a'],
      series: [{ label: 'A', data: [1] }],
    })
    const x = config.options?.scales?.x as Record<string, unknown> | undefined
    expect(x?.type).toBeUndefined()
    expect(x?.title).toEqual({ display: false, text: '' })
  })

  it('titles the y-axis and passes the dividers on, or leaves both out', () => {
    const configOf = (extra: Partial<ChartRenderOptions>) =>
      buildChartConfiguration({
        kind: 'bar',
        labels: ['1', '2'],
        series: [{ label: 'A', data: [1, 2] }],
        ...extra,
      }).options

    const divided = configOf({ yTitle: 'SWOLF', dividers: [1] })
    expect(divided?.scales?.y).toMatchObject({ title: { display: true, text: 'SWOLF' } })
    expect(divided?.plugins?.dividers).toEqual({ before: [1] })

    const plain = configOf({})
    expect(plain?.scales?.y).toMatchObject({ title: { display: false } })
    expect(plain?.plugins?.dividers).toEqual({ before: [] })
  })

  describe('with stacked bars', () => {
    const stacked = buildChartConfiguration({
      kind: 'bar',
      labels: ['1', '2'],
      series: [
        { label: 'Time', data: [27.6, 30], valueFormat: (value) => `${Math.round(value)} s` },
        { label: 'Strokes', data: [14, Number.NaN] },
      ],
      stackedTotal: 'SWOLF',
      valueFormat: (value) => value.toFixed(0),
    })
    type Tooltip = Record<'label' | 'footer', (items: unknown) => string>
    const tooltip = stacked.options?.plugins?.tooltip?.callbacks as unknown as Tooltip
    const item = (y: number) => ({ parsed: { y } })

    it('stacks both axes and reads a whole bar at once', () => {
      expect(stacked.options?.scales?.x?.stacked).toBe(true)
      expect(stacked.options?.scales?.y?.stacked).toBe(true)
      expect(stacked.options?.interaction).toEqual({ mode: 'index', intersect: false })
    })

    it('formats a series with its own formatter and names the sum', () => {
      const label = tooltip.label({ ...item(27.6), datasetIndex: 0, dataset: { label: 'Time' } })

      expect(label).toBe('Time: 28 s')
      expect(tooltip.footer([item(27.6), item(14)])).toBe('SWOLF: 42')
    })

    it('names no sum when a value is missing', () => {
      expect(tooltip.footer([item(30)])).toBe('')
      expect(tooltip.footer([item(30), item(Number.NaN)])).toBe('')
    })

    it('leaves other charts side by side and without a sum', () => {
      const plain = buildChartConfiguration({ kind: 'bar', series: [{ label: 'A', data: [1] }] })
      const callbacks = plain.options?.plugins?.tooltip?.callbacks as unknown as Tooltip

      expect(plain.options?.scales?.y?.stacked).toBe(false)
      expect(plain.options?.interaction).toBeUndefined()
      expect(callbacks.footer([item(1)])).toBe('')
    })
  })

  it('leaves the y-axis upright without explicit options', () => {
    const config = buildChartConfiguration({ kind: 'line', series: [{ label: 'A', data: [1] }] })
    const y = config.options?.scales?.y as Record<string, unknown> | undefined
    expect(y?.reverse).toBe(false)
  })

  it('adds pan/zoom config when zoom is enabled and omits it otherwise', () => {
    const zoomed = buildChartConfiguration({
      kind: 'line',
      series: [{ label: 'HR', data: [1] }],
      zoom: true,
    })
    const zoom = zoomed.options?.plugins?.zoom as
      { pan?: { enabled?: boolean }; limits?: unknown } | undefined
    expect(zoom?.pan?.enabled).toBe(true)
    // Zooming out or panning stops at the data's own range.
    expect(zoom?.limits).toEqual({ x: { min: 'original', max: 'original' } })

    const plain = buildChartConfiguration({ kind: 'line', series: [{ label: 'A', data: [1] }] })
    expect(plain.options?.plugins?.zoom).toBeUndefined()
  })
})

describe('createChartJsChartProvider', () => {
  it('names the provider and registers as available behind the seam', () => {
    const provider = createChartJsChartProvider()
    expect(provider.name).toBe('chartjs')

    setChartProvider(provider)
    const { provider: active, isAvailable } = useChartProvider()
    expect(active.name).toBe('chartjs')
    expect(isAvailable).toBe(true)
  })
})
