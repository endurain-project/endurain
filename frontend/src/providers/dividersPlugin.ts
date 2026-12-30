import type { ChartType, Plugin } from 'chart.js'

import { themeColor } from '@/lib/themeColor'

/** Options of {@link dividersPlugin}. */
export interface DividersOptions {
  /** The slots of the category axis a line stands in front of, by index. */
  before: number[]
}

declare module 'chart.js' {
  interface PluginOptionsByType<TType extends ChartType> {
    dividers?: DividersOptions
  }
}

const DASH = [4, 4]
const OPACITY = 0.5

/** Draws a dashed line between the slots of a category axis where one group of bars ends and the next starts. */
export const dividersPlugin: Plugin<ChartType, DividersOptions> = {
  id: 'dividers',
  defaults: { before: [] },
  beforeDatasetsDraw(chart, _args, { before }) {
    const { ctx, chartArea, scales } = chart
    if (before.length === 0 || !scales.x) {
      return
    }
    ctx.save()
    ctx.beginPath()
    // A zoomed chart has lines outside of what it shows.
    ctx.rect(chartArea.left, chartArea.top, chartArea.width, chartArea.height)
    ctx.clip()
    ctx.beginPath()
    for (const index of before) {
      const x = (scales.x.getPixelForValue(index - 1) + scales.x.getPixelForValue(index)) / 2
      ctx.moveTo(x, chartArea.top)
      ctx.lineTo(x, chartArea.bottom)
    }
    ctx.strokeStyle = themeColor('--foreground')
    ctx.globalAlpha = OPACITY
    ctx.lineWidth = 1
    ctx.setLineDash(DASH)
    ctx.stroke()
    ctx.restore()
  },
}
