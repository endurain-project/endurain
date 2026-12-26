import type { Chart, ChartType, Plugin } from 'chart.js'

/** Options of {@link lockedDaysPlugin}. */
export interface LockedDaysOptions {
  /** How many slots at the start of the category axis stand for days the server does not send. */
  slots: number
}

declare module 'chart.js' {
  interface PluginOptionsByType<TType extends ChartType> {
    lockedDays?: LockedDaysOptions
  }
}

/** The made-up lines, one per series: heights at even steps, as shares of the plot from its top. */
const CURVES = [
  [0.68, 0.72, 0.55, 0.6, 0.4, 0.46, 0.34, 0.42],
  [0.5, 0.34, 0.62, 0.7, 0.36, 0.3, 0.58, 0.48],
  [0.3, 0.38, 0.26, 0.48, 0.66, 0.52, 0.6, 0.74],
]

/** The made-up bars, repeated over the slots: heights as shares of the plot. */
const BARS = [0.42, 0.7, 0.34, 0.56, 0.8, 0.46, 0.64, 0.3, 0.74, 0.5]

/** The width of a made-up bar as a share of its slot, as Chart.js draws the real ones. */
const BAR_WIDTH = 0.72
const LINE_WIDTH = 3
const BLUR = 8
const OPACITY = 0.55

/**
 * Draws a made-up line and the area under it for a series, up to the first day that is sent, so both read as one line.
 *
 * @param chart - The chart being drawn.
 * @param index - The series, which picks the line.
 * @param slots - How many slots the line spans.
 */
function drawLine(chart: Chart, index: number, slots: number): void {
  const { ctx, chartArea, scales } = chart
  const start = chartArea.left - chart.width
  const width = scales.x!.getPixelForValue(slots) - chartArea.left
  // At most one bend for each day, so a line over few of them is not squeezed.
  const curve = CURVES[index % CURVES.length]!.slice(-slots)
  const step = width / curve.length
  const points = curve.map((share, position) => ({
    x: start + position * step,
    y: chartArea.top + share * chartArea.height,
  }))
  const dataset = chart.data.datasets[index]!
  const firstSent = dataset.data[slots]
  const end = {
    x: start + curve.length * step,
    y:
      typeof firstSent === 'number' && Number.isFinite(firstSent)
        ? scales.y!.getPixelForValue(firstSent)
        : points[points.length - 1]!.y,
  }

  const line = new Path2D()
  line.moveTo(points[0]!.x, points[0]!.y)
  // Each point bends the line between the middles of its two segments, which rounds every corner.
  points.slice(1).forEach((point, position) => {
    const next = points[position + 2] ?? end
    line.quadraticCurveTo(point.x, point.y, (point.x + next.x) / 2, (point.y + next.y) / 2)
  })
  line.lineTo(end.x, end.y)
  ctx.shadowColor = String(dataset.borderColor)
  ctx.stroke(line)

  // The area runs past both ends and is cut off there, so the blur does not fade it out next to the real one.
  const area = new Path2D(line)
  const base = scales.y!.getBasePixel()
  area.lineTo(end.x + 2 * BLUR, end.y)
  area.lineTo(end.x + 2 * BLUR, base)
  area.lineTo(start - 2 * BLUR, base)
  area.lineTo(start - 2 * BLUR, points[0]!.y)
  ctx.save()
  ctx.beginPath()
  ctx.rect(chartArea.left, chartArea.top, width, chartArea.height)
  ctx.clip()
  ctx.globalAlpha = 1
  ctx.shadowColor = String(dataset.backgroundColor)
  ctx.fill(area)
  ctx.restore()
}

/**
 * Draws a made-up bar for a series in each slot.
 *
 * @param chart - The chart being drawn.
 * @param index - The series, which gives the colour.
 * @param slots - How many slots get a bar.
 */
function drawBars(chart: Chart, index: number, slots: number): void {
  const { ctx, chartArea, scales } = chart
  ctx.shadowColor = String(chart.data.datasets[index]!.borderColor)
  const slotWidth = scales.x!.getPixelForValue(1) - scales.x!.getPixelForValue(0)
  const width = slotWidth * BAR_WIDTH
  for (let slot = 0; slot < slots; slot += 1) {
    const height = BARS[slot % BARS.length]! * chartArea.height
    const x = scales.x!.getPixelForValue(slot) - width / 2 - chart.width
    ctx.fillRect(x, chartArea.bottom - height, width, height)
  }
}

/**
 * Draws a blurred, made-up shape where a chart has days the server does not send, on the chart's own axes and in the
 * colours of its series. The shape is the same for everyone; only the end of a line comes from the data, and that is
 * the first day that is sent.
 */
export const lockedDaysPlugin: Plugin<ChartType, LockedDaysOptions> = {
  id: 'lockedDays',
  defaults: { slots: 0 },
  beforeDatasetsDraw(chart, _args, { slots }) {
    if (slots === 0) {
      return
    }
    const { ctx, chartArea } = chart
    ctx.save()
    ctx.beginPath()
    ctx.rect(chartArea.left, chartArea.top, chartArea.width, chartArea.height)
    ctx.clip()
    // Safari has no canvas `filter`, so the shape is drawn outside the chart and only its blurred shadow falls on it.
    ctx.shadowBlur = BLUR * chart.currentDevicePixelRatio
    ctx.shadowOffsetX = chart.width * chart.currentDevicePixelRatio
    ctx.globalAlpha = OPACITY
    ctx.lineWidth = LINE_WIDTH
    chart.data.datasets.forEach((dataset, index) => {
      // A dashed series is a reference line, which is known for every day.
      if ('borderDash' in dataset || !chart.isDatasetVisible(index)) {
        return
      }
      if ((chart.config as { type?: ChartType }).type === 'bar') {
        drawBars(chart, index, slots)
      } else {
        drawLine(chart, index, slots)
      }
    })
    ctx.restore()
  },
}
