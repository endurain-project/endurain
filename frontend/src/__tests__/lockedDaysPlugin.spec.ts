import { describe, expect, it, vi } from 'vitest'
import type { Chart } from 'chart.js'

import { lockedDaysPlugin } from '@/providers/lockedDaysPlugin'

vi.mock('@/lib/themeColor', () => ({ themeColor: (token: string) => token }))

/** What was drawn, in order. */
let calls: unknown[][] = []
const record =
  (name: string) =>
  (...args: unknown[]) =>
    calls.push([name, ...args])

interface Series {
  color: string
  data: number[]
  hidden?: boolean
  dashed?: boolean
}

/** Draws the days left out of a chart 200 wide with 4 slots, and returns what reached the canvas. */
function draw(
  type: 'line' | 'bar',
  slots: number,
  series: Series[],
  message = 'None',
  stacked = false,
) {
  calls = []
  const colors: string[] = []
  const barColors: string[] = []
  const ctx = {
    save: vi.fn<() => void>(),
    restore: vi.fn<() => void>(),
    beginPath: record('beginPath'),
    rect: record('rect'),
    clip: record('clip'),
    moveTo: record('moveTo'),
    lineTo: record('lineTo'),
    quadraticCurveTo: record('quadraticCurveTo'),
    fillRect: (...args: unknown[]) => {
      calls.push(['fillRect', ...args])
      barColors.push(ctx.shadowColor)
    },
    stroke: () => colors.push(ctx.shadowColor),
    fill: record('fill'),
    roundRect: record('roundRect'),
    fillText: record('fillText'),
    measureText: (text: string) => ({ width: text.length * 6 }),
    shadowColor: '',
  }
  const chart = {
    ctx,
    width: 200,
    currentDevicePixelRatio: 1,
    chartArea: { left: 0, right: 200, top: 0, bottom: 100, width: 200, height: 100 },
    config: { type },
    options: {
      font: { size: 12, family: 'sans-serif' },
      scales: { x: { stacked }, y: { stacked } },
    },
    data: {
      datasets: series.map(({ color, data, dashed }) => ({
        borderColor: color,
        data,
        ...(dashed ? { borderDash: [6, 6] } : {}),
      })),
    },
    scales: {
      x: { getPixelForValue: (index: number) => index * 50 },
      y: { getPixelForValue: (value: number) => 100 - value },
    },
    isDatasetVisible: (index: number) => !series[index]!.hidden,
  }
  const options = { slots, message }
  lockedDaysPlugin.beforeDatasetsDraw!(chart as unknown as Chart, { cancelable: true }, options)
  const shape = { calls, colors: [...colors], barColors: [...barColors] }
  calls = []
  lockedDaysPlugin.afterDatasetsDraw!(chart as unknown as Chart, {}, options, false)
  return { ...shape, lines: calls.filter(([name]) => name === 'fillText') }
}

const sent = [Number.NaN, Number.NaN, 40, 60]

describe('lockedDaysPlugin', () => {
  it('draws nothing when every day is sent', () => {
    expect(draw('line', 0, [{ color: 'red', data: [1, 2, 3, 4] }]).calls).toEqual([])
  })

  it('draws one line for each series the chart shows, in its colour', () => {
    const { colors } = draw('line', 2, [
      { color: 'red', data: sent },
      { color: 'green', data: sent, hidden: true },
      { color: 'blue', data: sent },
      { color: 'grey', data: sent, dashed: true },
    ])

    expect(colors).toEqual(['red', 'blue'])
  })

  it('ends the line where the first day that is sent starts', () => {
    const { calls } = draw('line', 2, [{ color: 'red', data: sent }])

    // Drawn one chart width to the left; only its blurred shadow falls on the chart.
    expect(calls.find(([name]) => name === 'lineTo')).toEqual(['lineTo', 100 - 200, 60])
  })

  it('shades only the days that are sent, so the made-up line is not read as data', () => {
    const { calls } = draw('line', 2, [{ color: 'red', data: sent }])

    expect(calls.filter(([name]) => name === 'fill')).toEqual([])
  })

  it('takes nothing but that first day from the data', () => {
    const line = (data: number[]) => draw('line', 2, [{ color: 'red', data }]).calls

    expect(line(sent)).toEqual(line([Number.NaN, Number.NaN, 40, 5]))
  })

  it('draws the bars the same whatever the data is, one for each slot', () => {
    const bars = (data: number[]) => draw('bar', 2, [{ color: 'red', data }]).calls

    expect(bars(sent).filter(([name]) => name === 'fillRect')).toHaveLength(2)
    expect(bars(sent)).toEqual(bars([Number.NaN, Number.NaN, 1, 2]))
  })

  it('draws the bars of each series the chart shows when they are not stacked', () => {
    const { barColors } = draw('bar', 2, [
      { color: 'red', data: sent },
      { color: 'green', data: sent },
    ])

    expect(barColors).toEqual(['red', 'red', 'green', 'green'])
  })

  it.each([
    ['the first series', [false, false, false], 'red'],
    ['the first one still shown', [true, false, false], 'green'],
  ])('draws one bar for each slot of a stacked chart, in the colour of %s', (_, hidden, color) => {
    const series = ['red', 'green', 'blue'].map((name, index) => ({
      color: name,
      data: sent,
      hidden: hidden[index],
    }))
    const { barColors } = draw('bar', 2, series, 'None', true)

    expect(barColors).toEqual([color, color])
  })

  it.each([
    ['line', 50],
    // The bars of the last slot and of the first day that is sent meet halfway between them.
    ['bar', 37.5],
  ] as const)('writes the message in the middle of the area on a %s chart', (type, middle) => {
    const { lines } = draw(type, 2, [{ color: 'red', data: sent }])

    expect(lines).toEqual([['fillText', 'None', middle, 50]])
  })

  it('wraps a message that is wider than the area, between words', () => {
    const { lines } = draw('line', 2, [{ color: 'red', data: sent }], 'The last 30 days')

    expect(lines).toEqual([
      ['fillText', 'The last', 50, 42],
      ['fillText', '30 days', 50, 58],
    ])
  })

  it('gives every line the width of the longest word when the area is narrower', () => {
    const { lines } = draw(
      'line',
      2,
      [{ color: 'red', data: sent }],
      'Gesundheitsdaten der 30 Tage',
    )

    expect(lines.map(([, text]) => text)).toEqual(['Gesundheitsdaten', 'der 30 Tage'])
  })

  it('wraps a message in a script that puts no spaces between words', () => {
    const { lines } = draw('line', 2, [{ color: 'red', data: sent }], '仅提供最近 30 天的健康数据')

    expect(lines.length).toBeGreaterThan(1)
    expect(lines.map(([, text]) => text).join('')).toBe('仅提供最近 30 天的健康数据')
  })

  it('writes nothing when every day is sent', () => {
    expect(draw('line', 0, [{ color: 'red', data: [1, 2, 3, 4] }]).lines).toEqual([])
  })
})
