/**
 * Chart provider seam. Activity and Home surfaces render metric charts through
 * this abstraction so the concrete charting library (Chart.js, unovis, ECharts,
 * …) can be swapped — or omitted on minimal builds — without touching any view.
 * Self-hosted instances run the default no-op until a provider is registered
 * during bootstrap.
 *
 * This module intentionally ships no charting dependency; it defines only the
 * contract and registration seam.
 */
import { createProviderSeam } from '@/composables/createProviderSeam'

/** Supported chart geometries. */
export type ChartKind = 'line' | 'area' | 'bar'

/** A single named data series. */
export interface ChartSeries {
  /** Series label shown in legends/tooltips. */
  label: string
  /** Numeric values aligned to {@link ChartRenderOptions.labels} or {@link ChartRenderOptions.xValues}. */
  data: number[]
  /** Optional explicit colour; providers may fall back to a palette. */
  color?: string
  /**
   * Renders the series as a dashed reference line — e.g. a target/goal — drawn
   * as a line overlay even on bar charts (a mixed bar/line chart). Providers
   * without dashed support fall back to a solid line.
   */
  dashed?: boolean
  /** Formatter of this series' values in the tooltip, in place of {@link ChartRenderOptions.valueFormat}. */
  valueFormat?: (value: number) => string
}

/** The first part of the charted time, when the server does not send it. */
export interface ChartLockedDays {
  /** Its share of the charted time, above 0 and up to 1. */
  share: number
  /** What the chart says in its place. */
  message: string
}

/** Options controlling a single chart render. */
export interface ChartRenderOptions {
  /** Chart geometry. */
  kind: ChartKind
  /** One or more series to plot. */
  series: ChartSeries[]
  /** X-axis category labels aligned to each series' values. */
  labels?: string[]
  /**
   * The charted time before the first label that the server does not send; omitted when it sends everything. It is
   * drawn on the same axes as a blurred, made-up shape with its message. Its width follows its share only between a
   * third and half of the chart, so the message fits and the values that are sent stay readable.
   */
  locked?: ChartLockedDays
  /**
   * X positions aligned to each series' values, plotted on a linear axis in place of
   * {@link ChartRenderOptions.labels}, so the samples sit at their real distance or time. `NaN`
   * leaves a sample out.
   */
  xValues?: number[]
  /** Title shown under the x-axis; omitted, the axis has none. */
  xTitle?: string
  /** Formatter for the x values of {@link ChartRenderOptions.xValues} on the ticks and in the tooltip. */
  xFormat?: (value: number) => string
  /** Title beside the y-axis; omitted, the axis has none. */
  yTitle?: string
  /**
   * The {@link ChartRenderOptions.labels} a new group starts at, by index, each with a dashed line in front of it.
   */
  dividers?: number[]
  /**
   * Optional unit suffix for x-axis values (e.g. `km`, `mi`). Appended to the
   * tooltip's x value so a hover reads `0.7 km` rather than a bare `0.7`; axis
   * ticks stay unitless to avoid clutter. Empty/omitted for self-describing
   * axes such as time.
   */
  xUnit?: string
  /**
   * Optional formatter applied to y-axis ticks and tooltip values. Lets a
   * fitness surface render domain units (pace `M:SS`, `bpm`, `W`) without the
   * view knowing the charting library. Receives the raw numeric value.
   */
  valueFormat?: (value: number) => string
  /**
   * Stacks the series of a bar chart on each other; the tooltip then lists them all and names their sum with this
   * label, unless a value is missing.
   */
  stackedTotal?: string
  /**
   * Inverts the y-axis so smaller values sit at the top. Used for pace charts
   * where a lower (faster) pace is "better".
   */
  invertY?: boolean
  /**
   * Enables interactive pan/zoom along the x-axis (wheel + drag on desktop,
   * pinch on touch). Providers without zoom support ignore this.
   */
  zoom?: boolean
}

/** A section of a chart's linear x-axis, between two of its x values. */
export interface ChartSection {
  from: number
  to: number
}

/** Imperative handle to a mounted chart, returned by {@link ChartProvider.mount}. */
export interface ChartInstance {
  /** Re-renders the chart with new options (e.g. after data refresh). */
  update(options: ChartRenderOptions): void
  /** Shades a section of the x-axis, or none for `null`, and keeps the zoom. It stays through an update. */
  highlight(section: ChartSection | null): void
  /** Tears down the chart and releases resources. */
  destroy(): void
}

/**
 * Pluggable chart renderer.
 *
 * @property name - Stable identifier of the concrete implementation.
 * @property mount - Mounts a chart into `target` and returns its handle.
 */
export interface ChartProvider {
  readonly name: string
  mount(target: HTMLElement, options: ChartRenderOptions): ChartInstance
}

/**
 * Default provider used until a real one is registered. It renders nothing and
 * reports as unavailable so consumers can show a fallback surface instead.
 */
const noopChartProvider: ChartProvider = {
  name: 'noop',
  mount() {
    return {
      update() {},
      highlight() {},
      destroy() {},
    }
  },
}

const seam = createProviderSeam<ChartProvider>(noopChartProvider)

/**
 * Registers the active chart provider. Call once during bootstrap on
 * deployments that bundle a charting library.
 *
 * @param next - The provider to install.
 */
export function setChartProvider(next: ChartProvider): void {
  seam.set(next)
}

/** Result of {@link useChartProvider}. */
export interface UseChartProvider {
  /** The active provider (the no-op when none is registered). */
  provider: ChartProvider
  /** `true` when a real provider has been registered. */
  isAvailable: boolean
}

/**
 * Chart provider hook.
 *
 * @returns The active provider plus an availability flag for fallback UI.
 */
export function useChartProvider(): UseChartProvider {
  return {
    provider: seam.get(),
    isAvailable: seam.isRegistered(),
  }
}
