import type { Chart } from 'chart.js'
import { describe, expect, it, vi } from 'vitest'

import { dividersPlugin } from '@/providers/dividersPlugin'

/** Draws the dividers of a chart whose slots are 50 wide, and returns the x of each line. */
function draw(before: number[]) {
  const lines: number[] = []
  const stroke = vi.fn<() => void>()
  const ctx = {
    save: vi.fn<() => void>(),
    restore: vi.fn<() => void>(),
    beginPath: vi.fn<() => void>(),
    rect: vi.fn<() => void>(),
    clip: vi.fn<() => void>(),
    setLineDash: vi.fn<() => void>(),
    moveTo: (x: number) => lines.push(x),
    lineTo: vi.fn<() => void>(),
    stroke,
  }
  const chart = {
    ctx,
    chartArea: { left: 0, right: 200, top: 0, bottom: 100, width: 200, height: 100 },
    scales: { x: { getPixelForValue: (index: number) => index * 50 + 25 } },
  }
  dividersPlugin.beforeDatasetsDraw!(chart as unknown as Chart, { cancelable: true }, { before })
  return { lines, stroke }
}

describe('dividersPlugin', () => {
  it('draws a line halfway between a slot and the one before it', () => {
    const { lines, stroke } = draw([1, 3])

    expect(lines).toEqual([50, 150])
    expect(stroke).toHaveBeenCalledOnce()
  })

  it('draws nothing without dividers', () => {
    expect(draw([]).stroke).not.toHaveBeenCalled()
  })
})
