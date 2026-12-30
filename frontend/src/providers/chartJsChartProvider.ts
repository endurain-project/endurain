/**
 * Concrete Chart.js implementation of the {@link ChartProvider} seam. Registered
 * during bootstrap so Activity and Home surfaces can render metric charts. Kept
 * behind the seam so minimal builds can omit Chart.js entirely.
 *
 * The pure {@link buildChartConfiguration} helper is exported so the seam →
 * Chart.js translation can be unit-tested without a canvas.
 */
import { Chart, registerables, type ChartConfiguration, type ChartDataset } from 'chart.js'
import zoomPlugin from 'chartjs-plugin-zoom'

import type {
  ChartInstance,
  ChartProvider,
  ChartRenderOptions,
  ChartSection,
} from '@/composables/useChartProvider'
import { numberLocale } from '@/utils/formatNumber'

import { dividersPlugin } from './dividersPlugin'
import { lockedDaysPlugin } from './lockedDaysPlugin'
import { sectionPlugin, shadeSection } from './sectionPlugin'

Chart.register(...registerables, zoomPlugin, dividersPlugin, lockedDaysPlugin, sectionPlugin)

/** Design-token-aligned series palette, brand teal first. */
export const DEFAULT_CHART_PALETTE: readonly string[] = [
  '#1d9e75',
  '#2563eb',
  '#f59e0b',
  '#ef4444',
  '#8b5cf6',
  '#14b8a6',
]

/** Configuration for the Chart.js provider. */
export interface ChartJsChartProviderConfig {
  /** Colour palette used for series without an explicit colour. */
  palette?: readonly string[]
}

/**
 * Picks a deterministic colour for a series, honouring an explicit colour when
 * provided and otherwise cycling the palette.
 *
 * @param index - Zero-based series index.
 * @param explicit - The series' own colour, if any.
 * @param palette - Palette to cycle when no explicit colour is set.
 * @returns A concrete colour string.
 */
function colorFor(index: number, explicit: string | undefined, palette: readonly string[]): string {
  if (explicit) {
    return explicit
  }
  // The literal fallback guards the (impossible in practice) empty-palette case
  // so the return type stays a non-nullable string under noUncheckedIndexedAccess.
  return palette[index % palette.length] ?? DEFAULT_CHART_PALETTE[0] ?? '#1d9e75'
}

/** Converts a 6-digit hex colour to an `rgba()` string at the given alpha. */
function hexToRgba(hex: string, alpha: number): string {
  const normalized = hex.replace('#', '')
  const r = Number.parseInt(normalized.slice(0, 2), 16)
  const g = Number.parseInt(normalized.slice(2, 4), 16)
  const b = Number.parseInt(normalized.slice(4, 6), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

/**
 * Opacity of the flat fill under line/area charts. A calm translucent tint
 * rather than a gradient, per the design system's "flat fills with opacity"
 * rule.
 */
const AREA_FILL_ALPHA = 0.15

/** Radius of the marker drawn on a point no line segment reaches (a line needs two points to show). */
const LONE_POINT_RADIUS = 4

/**
 * Point marker radius for each point of a series: hidden where the line passes
 * through it, but visible on a point with no drawn neighbour, so it still renders.
 *
 * @param data - The series values.
 * @param xValues - Each value's x position, when the chart has a linear x-axis.
 * @returns The Chart.js `pointRadius` of each point.
 */
function pointRadiiFor(data: readonly number[], xValues: readonly number[] | undefined): number[] {
  const drawn = data.map(
    (y, index) => Number.isFinite(y) && (!xValues || Number.isFinite(xValues[index])),
  )
  return drawn.map((isDrawn, index) =>
    isDrawn && !drawn[index - 1] && !drawn[index + 1] ? LONE_POINT_RADIUS : 0,
  )
}

/** The least of the width the days that are not sent take, so their message fits. */
const MIN_LOCKED_SHARE = 1 / 3
/** The most of the width they take, so the others stay readable. */
const MAX_LOCKED_SHARE = 1 / 2

/**
 * How many empty slots stand for the days that are not sent, before the ones that are.
 *
 * @param sent - How many values each series has.
 * @param share - The share of the charted time that is not sent, above 0 and up to 1.
 * @returns The number of slots.
 */
function lockedSlotsFor(sent: number, share: number): number {
  const drawn = Math.min(Math.max(share, MIN_LOCKED_SHARE), MAX_LOCKED_SHARE)
  return Math.max(1, Math.round((sent * drawn) / (1 - drawn)))
}

/**
 * Drops the round tick next to the first or last tick when it sits closer than half a tick
 * spacing, so the bound labels Chart.js adds at the data's ends never overprint it.
 *
 * @param scale - The scale whose built ticks are thinned in place.
 */
function dropTicksCrowdingBounds(scale: { ticks: { value: number }[] }): void {
  const { ticks } = scale
  if (ticks.length < 3) {
    return
  }
  const [first, second, third] = ticks
  const [last, beforeLast, beforeThat] = [...ticks].reverse()
  // Judge both ends before removing either, so a drop never shifts the other's positions.
  const dropLast = last!.value - beforeLast!.value < (beforeLast!.value - beforeThat!.value) / 2
  const dropFirst = second!.value - first!.value < (third!.value - second!.value) / 2
  if (dropLast) {
    ticks.splice(ticks.length - 2, 1)
  }
  if (dropFirst) {
    ticks.splice(1, 1)
  }
}

/**
 * Translates seam {@link ChartRenderOptions} into a Chart.js configuration.
 * Pure and deterministic so it can be unit-tested without a canvas.
 *
 * @param options - The chart to render.
 * @param palette - Optional colour palette for series without explicit colours.
 * @returns A Chart.js configuration object.
 */
export function buildChartConfiguration(
  options: ChartRenderOptions,
  palette: readonly string[] = DEFAULT_CHART_PALETTE,
): ChartConfiguration<'line' | 'bar'> {
  const type: 'line' | 'bar' = options.kind === 'bar' ? 'bar' : 'line'
  const { xValues, xFormat, stackedTotal } = options
  const stacked = stackedTotal !== undefined
  const formatY = (value: number): string => options.valueFormat?.(value) ?? String(value)
  // On a linear x-axis each value is a point at its x; on a category axis it sits at its label.
  const points = (data: number[]): number[] | { x: number; y: number }[] =>
    xValues ? data.map((y, index) => ({ x: xValues[index] ?? Number.NaN, y })) : data
  const labels = options.labels ?? []
  const lockedSlots = options.locked ? lockedSlotsFor(labels.length, options.locked.share) : 0
  const lockedValues = (value: number): number[] => Array.from({ length: lockedSlots }, () => value)
  const formatX = (value: number): string => xFormat?.(value) ?? String(value)

  const datasets: ChartDataset<'line' | 'bar'>[] = options.series.map((series, index) => {
    // A reference line is known for every day; the values of the others are not.
    const data = [
      ...lockedValues(series.dashed ? (series.data[0] ?? Number.NaN) : Number.NaN),
      ...series.data,
    ]
    const color = colorFor(index, series.color, palette)
    // A dashed series is a reference/target line: render it as a dashed line
    // overlay regardless of the chart's geometry, so it sits on top of bars as a
    // mixed bar/line chart.
    if (series.dashed) {
      return {
        type: 'line',
        label: series.label,
        data: points(data),
        borderColor: color,
        backgroundColor: color,
        borderWidth: 2,
        borderDash: [6, 6],
        fill: false,
        tension: 0,
        pointRadius: pointRadiiFor(data, xValues),
      }
    }
    // Line/area charts get a flat translucent fill below the line (a calm tint,
    // not a gradient — per the design system); bars stay solid.
    const filled = type === 'line'
    return {
      label: series.label,
      data: points(data),
      borderColor: color,
      backgroundColor: filled ? hexToRgba(color, AREA_FILL_ALPHA) : color,
      borderWidth: 2,
      fill: filled,
      tension: 0.3,
      pointRadius: pointRadiiFor(data, xValues),
    }
  })

  return {
    type,
    data: {
      labels: xValues ? undefined : [...Array.from({ length: lockedSlots }, () => ''), ...labels],
      datasets,
    },
    options: {
      locale: numberLocale(),
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      // A stacked bar is read whole, wherever the pointer is on it.
      ...(stacked && { interaction: { mode: 'index', intersect: false } }),
      plugins: {
        legend: { display: options.series.length > 1 },
        dividers: { before: options.dividers ?? [] },
        lockedDays: { slots: lockedSlots, message: options.locked?.message ?? '' },
        tooltip: {
          callbacks: {
            // X value (tooltip title): append the axis unit (e.g. `0.7 km`) so a
            // hover is self-describing. Distance-less charts pass no unit.
            title: (items) => {
              const item = items[0]
              let raw = item?.label ?? ''
              if (xValues) {
                const x = item?.parsed.x
                raw = typeof x === 'number' ? formatX(x) : ''
              }
              return options.xUnit && raw ? `${raw} ${options.xUnit}` : raw
            },
            // Y value: `<series>: <formatted>` using the domain formatter.
            label: (ctx) => {
              const y = ctx.parsed.y
              if (y === null || y === undefined) {
                return ctx.dataset.label ?? ''
              }
              const formatted = options.series[ctx.datasetIndex]?.valueFormat?.(y) ?? formatY(y)
              return ctx.dataset.label ? `${ctx.dataset.label}: ${formatted}` : formatted
            },
            footer: (items) => {
              const values = items.map((item) => item.parsed.y ?? Number.NaN)
              const total = values.reduce((sum, value) => sum + value, 0)
              return stacked && values.length === options.series.length && Number.isFinite(total)
                ? `${stackedTotal}: ${formatY(total)}`
                : ''
            },
          },
        },
        // Interactive pan/zoom along the distance axis; wheel + drag on
        // desktop, pinch on touch (the plugin handles pinch natively). Zooming
        // out and panning stop at the axis range the chart first drew.
        zoom: options.zoom
          ? {
              zoom: {
                wheel: { enabled: true },
                pinch: { enabled: true },
                mode: 'x',
              },
              pan: { enabled: true, mode: 'x' },
              limits: { x: { min: 'original', max: 'original' } },
            }
          : undefined,
      },
      scales: {
        x: {
          display: true,
          stacked,
          title: { display: Boolean(options.xTitle), text: options.xTitle ?? '' },
          // A linear axis spans the data, so it ends at the last sample rather than a round tick.
          ...(xValues
            ? {
                type: 'linear',
                bounds: 'data',
                afterBuildTicks: dropTicksCrowdingBounds,
                ticks: { callback: (value) => formatX(Number(value)) },
              }
            : {}),
        },
        y: {
          display: true,
          stacked,
          reverse: options.invertY ?? false,
          title: { display: Boolean(options.yTitle), text: options.yTitle ?? '' },
          ticks: options.valueFormat
            ? { callback: (value) => options.valueFormat?.(Number(value)) ?? String(value) }
            : {},
        },
      },
    },
  }
}

/**
 * Creates a Chart.js-backed chart provider.
 *
 * @param config - Optional palette override.
 * @returns A {@link ChartProvider} ready to register via `setChartProvider`.
 */
export function createChartJsChartProvider(config: ChartJsChartProviderConfig = {}): ChartProvider {
  const palette = config.palette ?? DEFAULT_CHART_PALETTE

  return {
    name: 'chartjs',
    mount(target: HTMLElement, options: ChartRenderOptions): ChartInstance {
      const canvas = document.createElement('canvas')
      target.replaceChildren(canvas)

      const initialConfig = buildChartConfiguration(options, palette)
      let currentType = initialConfig.type
      let chart = new Chart(canvas, initialConfig)

      return {
        update(next: ChartRenderOptions): void {
          const nextConfig = buildChartConfiguration(next, palette)
          // Chart.js can't swap a chart's geometry in place, so recreate when
          // the kind changes; otherwise patch the data and re-render.
          if (currentType !== nextConfig.type) {
            chart.destroy()
            chart = new Chart(canvas, nextConfig)
            currentType = nextConfig.type
            return
          }
          chart.data = nextConfig.data
          // All of them, not only the locale: the formatters live in the options too.
          chart.options = nextConfig.options ?? {}
          chart.update()
        },
        highlight(section: ChartSection | null): void {
          shadeSection(chart, section)
        },
        destroy(): void {
          chart.destroy()
        },
      }
    },
  }
}
