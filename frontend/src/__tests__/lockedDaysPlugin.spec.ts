import { describe, expect, it, vi } from 'vitest'
import type { Chart } from 'chart.js'

import { lockedDaysPlugin } from '@/providers/lockedDaysPlugin'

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
function draw(type: 'line' | 'bar', slots: number, series: Series[]) {
  calls = []
  const colors: string[] = []
  const ctx = {
    save: vi.fn<() => void>(),
    restore: vi.fn<() => void>(),
    beginPath: record('beginPath'),
    rect: record('rect'),
    clip: record('clip'),
    moveTo: record('moveTo'),
    lineTo: record('lineTo'),
    quadraticCurveTo: record('quadraticCurveTo'),
    fillRect: record('fillRect'),
    stroke: () => colors.push(ctx.shadowColor),
    fill: record('fill'),
    shadowColor: '',
  }
  const chart = {
    ctx,
    width: 200,
    currentDevicePixelRatio: 1,
    chartArea: { left: 0, right: 200, top: 0, bottom: 100, width: 200, height: 100 },
    config: { type },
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
  lockedDaysPlugin.beforeDatasetsDraw!(chart as unknown as Chart, { cancelable: true }, { slots })
  return { colors, calls }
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
})
