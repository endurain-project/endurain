import type { Chart, Plugin } from 'chart.js'

import type { ChartSection } from '@/composables/useChartProvider'

import { themeColor } from '@/lib/themeColor'

/** Opacity of the shade, which lies under the series. */
const SHADE_OPACITY = 0.14
/** Width of the lines at the ends of the section. */
const EDGE_WIDTH = 1

/** The highlighted section of each chart that has one. Kept off the options, so it outlives an update of them. */
const sections = new WeakMap<Chart, ChartSection>()

/**
 * Shades a section of a chart's linear x-axis, or takes the shade away, without touching its zoom.
 *
 * @param chart - The chart.
 * @param section - The section in x values, or `null` for none.
 */
export function shadeSection(chart: Chart, section: ChartSection | null): void {
  if (section) {
    sections.set(chart, section)
  } else {
    sections.delete(chart)
  }
  chart.draw()
}

/** Draws the shade {@link shadeSection} asks for. */
export const sectionPlugin: Plugin = {
  id: 'section',
  beforeDatasetsDraw(chart) {
    const section = sections.get(chart)
    const { ctx, chartArea, scales } = chart
    if (!section || !scales.x) {
      return
    }
    const from = scales.x.getPixelForValue(section.from)
    const to = scales.x.getPixelForValue(section.to)
    ctx.save()
    ctx.beginPath()
    ctx.rect(chartArea.left, chartArea.top, chartArea.width, chartArea.height)
    ctx.clip()
    ctx.fillStyle = themeColor('--foreground')
    ctx.globalAlpha = SHADE_OPACITY
    ctx.fillRect(from, chartArea.top, to - from, chartArea.height)
    ctx.globalAlpha = 1 / 2
    ctx.fillRect(from, chartArea.top, EDGE_WIDTH, chartArea.height)
    ctx.fillRect(to - EDGE_WIDTH, chartArea.top, EDGE_WIDTH, chartArea.height)
    ctx.restore()
  },
}
