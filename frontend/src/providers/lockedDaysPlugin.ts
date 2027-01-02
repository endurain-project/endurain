import type { Chart, ChartType, Plugin } from 'chart.js'

import { themeColor } from '@/lib/themeColor'

/** Options of {@link lockedDaysPlugin}. */
export interface LockedDaysOptions {
  /** How many slots at the start of the category axis stand for days the server does not send. */
  slots: number
  /** What the area of those days says. */
  message: string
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
/** The box of the message: the space inside it, and the least space beside it. */
const BOX_PADDING = { x: 10, y: 4 }
const BOX_MARGIN = 8
const BOX_RADIUS = 6
const LINE_GAP = 4

/** Whether a chart draws bars, which stand in the middle of their slot; a line starts at its edge. */
function hasBars(chart: Chart): boolean {
  return (chart.config as { type?: ChartType }).type === 'bar'
}

/** Whether a chart stacks its series on each other. */
function isStacked(chart: Chart): boolean {
  const scale = chart.options.scales?.y as { stacked?: boolean | 'single' } | undefined
  return Boolean(scale?.stacked)
}

/**
 * Draws a made-up line for a series up to the first day that is sent, so both read as one line. The area under it stays
 * empty, which tells it from the days that are sent.
 *
 * @param chart - The chart being drawn.
 * @param index - The series, which picks the line.
 * @param slots - How many slots the line spans.
 */
function drawLine(chart: Chart, index: number, slots: number): void {
  const { ctx, chartArea, scales } = chart
  const start = chartArea.left - chart.width
  // At most one bend for each day, so a line over few of them is not squeezed.
  const curve = CURVES[index % CURVES.length]!.slice(-slots)
  const step = (scales.x!.getPixelForValue(slots) - chartArea.left) / curve.length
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

  ctx.beginPath()
  ctx.moveTo(points[0]!.x, points[0]!.y)
  // Each point bends the line between the middles of its two segments, which rounds every corner.
  points.slice(1).forEach((point, position) => {
    const next = points[position + 2] ?? end
    ctx.quadraticCurveTo(point.x, point.y, (point.x + next.x) / 2, (point.y + next.y) / 2)
  })
  ctx.lineTo(end.x, end.y)
  ctx.shadowColor = String(dataset.borderColor)
  ctx.stroke()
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
 * Breaks a message into lines, between words, or between characters in a script that puts no spaces between words.
 *
 * @param ctx - The canvas, with the font set.
 * @param message - The message.
 * @param maxWidth - The width a line may take, or the longest word where that is wider.
 * @returns The lines.
 */
function wrap(ctx: CanvasRenderingContext2D, message: string, maxWidth: number): string[] {
  const words = message.match(/\s*(?:\p{Script=Han}|[^\s\p{Script=Han}]+)/gu) ?? []
  const longest = Math.max(...words.map((word) => ctx.measureText(word.trimStart()).width))
  const limit = Math.max(maxWidth, longest)
  const lines: string[] = []
  let line = ''
  for (const word of words) {
    if (line && ctx.measureText(line + word).width > limit) {
      lines.push(line)
      line = ''
    }
    line = line ? line + word : word.trimStart()
  }
  return [...lines, line]
}

/**
 * Writes the message in the middle of the area of the days that are not sent.
 *
 * @param chart - The chart being drawn.
 * @param options - How many slots the area spans, and the message.
 */
function drawMessage(chart: Chart, { slots, message }: LockedDaysOptions): void {
  const { ctx, chartArea, scales } = chart
  const firstSent = scales.x!.getPixelForValue(slots)
  const end = hasBars(chart) ? (scales.x!.getPixelForValue(slots - 1) + firstSent) / 2 : firstSent
  const { size, family } = chart.options.font as { size: number; family: string }
  const x = (chartArea.left + end) / 2
  const y = chartArea.top + chartArea.height / 2

  ctx.save()
  ctx.font = `${size}px ${family}`
  const lines = wrap(ctx, message, end - chartArea.left - 2 * (BOX_MARGIN + BOX_PADDING.x))
  const lineHeight = size + LINE_GAP
  const width = Math.max(...lines.map((line) => ctx.measureText(line).width)) + 2 * BOX_PADDING.x
  const height = lines.length * lineHeight + 2 * BOX_PADDING.y
  ctx.beginPath()
  ctx.roundRect(x - width / 2, y - height / 2, width, height, BOX_RADIUS)
  ctx.fillStyle = themeColor('--card')
  ctx.fill()
  ctx.strokeStyle = themeColor('--border')
  ctx.lineWidth = 1
  ctx.stroke()
  ctx.fillStyle = themeColor('--foreground')
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  lines.forEach((line, index) => {
    ctx.fillText(line, x, y + (index - (lines.length - 1) / 2) * lineHeight)
  })
  ctx.restore()
}

/**
 * Draws a blurred, made-up shape where a chart has days the server does not send, on the chart's own axes and in the
 * colours of its series, or of the first one shown when they are stacked. The shape is the same for everyone; only the
 * end of a line comes from the data, and that is the first day that is sent. A message over the shape says why it is
 * there.
 */
export const lockedDaysPlugin: Plugin<ChartType, LockedDaysOptions> = {
  id: 'lockedDays',
  defaults: { slots: 0, message: '' },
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
    // A dashed series is a reference line, which is known for every day.
    const shown = chart.data.datasets.flatMap((dataset, index) =>
      'borderDash' in dataset || !chart.isDatasetVisible(index) ? [] : [index],
    )
    // Every made-up bar stands on the axis, so those of stacked series would cover each other.
    const drawn = isStacked(chart) ? shown.slice(0, 1) : shown
    drawn.forEach((index) => {
      if (hasBars(chart)) {
        drawBars(chart, index, slots)
      } else {
        drawLine(chart, index, slots)
      }
    })
    ctx.restore()
  },
  // Over a reference line and under the tooltip.
  afterDatasetsDraw(chart, _args, options) {
    if (options.slots > 0) {
      drawMessage(chart, options)
    }
  },
}
