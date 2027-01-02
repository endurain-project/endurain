/**
 * Map provider seam. Activity, Home and global map surfaces render GPS tracks,
 * and the heatmap renders the density of the user's routes, through this
 * abstraction so the concrete mapping library (MapLibre by default)
 * can be swapped — or omitted entirely on minimal builds — without touching any
 * view. Self-hosted instances run the default no-op until a provider is
 * registered during bootstrap.
 *
 * This module intentionally ships no mapping dependency; it defines only the
 * contract and registration seam.
 */
import type { VNode } from 'vue'

import { createProviderSeam } from '@/composables/createProviderSeam'

/** A single geographic coordinate in decimal degrees. */
export interface GeoPoint {
  /** Latitude in decimal degrees. */
  lat: number
  /** Longitude in decimal degrees. */
  lng: number
}

/** One line of a map, in its own colour. */
export interface MapOverviewLine {
  /** Ordered coordinates of the line. */
  points: GeoPoint[]
  /** Line colour. */
  color: string
}

/** One line of a single-activity map, in its own colour. */
export interface MapTrackLine extends MapOverviewLine {
  /**
   * Context rather than the subject: drawn thinner and faded, under the other lines, and left out of the view the map
   * fits to. The other legs of a multisport activity on one leg's page.
   */
  muted?: boolean
}

/** The lines of one activity plus optional start/finish emphasis markers. */
export interface MapTrack {
  /** The lines, drawn in order: one for most activities, one per leg for a multisport activity. */
  lines: MapTrackLine[]
  /** Optional start point, emphasised with a distinct (green) marker. */
  start?: GeoPoint
  /** Optional finish point, emphasised with a distinct (red) marker. */
  finish?: GeoPoint
  /**
   * The part of `points` a draft trim would keep: drawn at full strength while the
   * rest of the track fades behind it, so the cut shows before it is applied.
   */
  preview?: GeoPoint[]
}

/** A place marked on a single-activity map with content of the caller's. */
export interface MapPin {
  /** Stable identifier, reported back when the pin is pointed at. */
  id: string
  /** Where it is centred. */
  point: GeoPoint
  /** What it marks, shown as its tooltip. */
  label: string
  /** Renders its content, at most {@link MAP_PIN_SIZE_PX} wide and high. */
  content: () => VNode
}

/** The side of the square a {@link MapPin} is drawn in, in pixels. */
export const MAP_PIN_SIZE_PX = 28

/** Options controlling a single map render. */
export interface MapRenderOptions {
  /** The track to display. */
  track: MapTrack
  /** Places marked on it, the most important first: one that would cover an earlier one is left out at that zoom. */
  pins?: readonly MapPin[]
  /** Part of the track to stress, over the rest of it faded; none for `null`. */
  highlight?: MapOverviewLine | null
  /** Called with the pin the pointer enters, and with `null` when it leaves. */
  onPinHover?: (id: string | null) => void
  /** Called with a pin that is clicked or tapped. */
  onPinSelect?: (id: string) => void
  /** Whether the map responds to pan/zoom. Defaults to provider preference. */
  interactive?: boolean
  /**
   * Whether a re-render refits the viewport to the track. Defaults to `true`; a
   * live preview re-renders on every drag tick and must hold the view it was given.
   */
  fitOnUpdate?: boolean
}

/** Imperative handle to a mounted map, returned by {@link MapProvider.mount}. */
export interface MapInstance {
  /** Redraws what changed; a new track is also fitted to. */
  update(options: MapRenderOptions): void
  /** Re-fits the viewport to the track's lines that are not muted (e.g. after the user panned). */
  recenter(): void
  /** Tears down the map and releases resources. */
  destroy(): void
}

/** The visible part of a map: its zoom level and its edges in decimal degrees. */
export interface MapViewport {
  /** Zoom level, Web Mercator with 256-pixel tiles. */
  zoom: number
  /** Western edge; can pass -180 when the map shows a wrapped copy of the world. */
  west: number
  /** Southern edge. */
  south: number
  /** Eastern edge; can pass 180 when the map shows a wrapped copy of the world. */
  east: number
  /** Northern edge. */
  north: number
}

/** One weighted point of a heatmap. */
export interface HeatPoint {
  /** Latitude in decimal degrees. */
  lat: number
  /** Longitude in decimal degrees. */
  lng: number
  /** Intensity, from 0 to 1. */
  weight: number
}

/** Options of a heatmap render. */
export interface HeatmapRenderOptions {
  /** Called once after mounting and after every pan or zoom ends, with the visible viewport. */
  onViewportChange: (viewport: MapViewport) => void
}

/** Imperative handle to a mounted heatmap, returned by {@link MapProvider.mountHeatmap}. */
export interface HeatmapInstance {
  /**
   * Replaces the drawn points, each the centre of a square cell of a grid.
   *
   * @param points - The weighted points.
   * @param cellSizePx - Side of a cell in screen pixels at the zoom the grid was built for, which sizes the dots.
   */
  setPoints(points: HeatPoint[], cellSizePx: number): void
  /** Fits the view to a box given as `[[south, west], [north, east]]`. */
  fitBounds(bounds: [[number, number], [number, number]]): void
  /** Tears down the map and releases resources. */
  destroy(): void
}

/** One track of an overview map, drawn among many others. */
export interface MapOverviewTrack {
  /** Stable identifier, reported back when any of its lines is clicked. */
  id: string
  /** Its lines, drawn and picked as one track: most tracks have one, a multisport activity one per leg. */
  lines: MapOverviewLine[]
  /** Colour of the dot the track is drawn as while too small to read. */
  color: string
}

/**
 * Options controlling an overview map render. A track too small to read at the current zoom is drawn as a dot, and
 * nearby dots merge into a bubble counting their tracks, which zooms in when clicked.
 */
export interface MapOverviewOptions {
  /** The tracks to display. */
  tracks: MapOverviewTrack[]
  /** Ids drawn emphasised; while it is not empty, every other track is dimmed. */
  highlighted: ReadonlySet<string>
  /**
   * Whether a track too small to read at the current zoom is drawn as a dot, nearby dots merging into a bubble that
   * counts them; when `false`, every track is drawn as its line at any zoom.
   */
  dots: boolean
  /**
   * Called with the ids of every track under a click, or at the map's centre when Enter is pressed on the map; an
   * empty list when there is none.
   */
  onSelect: (ids: string[]) => void
  /** The accessible name of a bubble that counts `count` tracks. */
  clusterLabel: (count: number) => string
}

/** Imperative handle to a mounted overview map, returned by {@link MapProvider.mountOverview}. */
export interface MapOverviewInstance {
  /** Redraws what changed, keeping the viewport unless none of the new tracks is in it. */
  update(options: MapOverviewOptions): void
  /** Fits the viewport to the current tracks. */
  recenter(): void
  /** Tears down the map and releases resources. */
  destroy(): void
}

/**
 * Pluggable map renderer.
 *
 * @property name - Stable identifier of the concrete implementation.
 * @property mount - Mounts a single-track map into `target` and returns its handle.
 * @property mountHeatmap - Mounts an interactive heatmap into `target` and returns its handle.
 * @property mountOverview - Mounts a map of many tracks into `target`, fitted to them, and returns its handle.
 */
export interface MapProvider {
  readonly name: string
  mount(target: HTMLElement, options: MapRenderOptions): MapInstance
  mountHeatmap(target: HTMLElement, options: HeatmapRenderOptions): HeatmapInstance
  mountOverview(target: HTMLElement, options: MapOverviewOptions): MapOverviewInstance
}

/**
 * Default provider used until a real one is registered. It renders nothing and
 * reports as unavailable so consumers can show a fallback surface instead.
 */
const noopMapProvider: MapProvider = {
  name: 'noop',
  mount() {
    return {
      update() {},
      recenter() {},
      destroy() {},
    }
  },
  mountHeatmap() {
    return {
      setPoints() {},
      fitBounds() {},
      destroy() {},
    }
  },
  mountOverview() {
    return {
      update() {},
      recenter() {},
      destroy() {},
    }
  },
}

const seam = createProviderSeam<MapProvider>(noopMapProvider)

/**
 * Registers the active map provider. Call once during bootstrap on deployments
 * that bundle a mapping library.
 *
 * @param next - The provider to install.
 */
export function setMapProvider(next: MapProvider): void {
  seam.set(next)
}

/** Result of {@link useMapProvider}. */
export interface UseMapProvider {
  /** The active provider (the no-op when none is registered). */
  provider: MapProvider
  /** `true` when a real provider has been registered. */
  isAvailable: boolean
}

/**
 * Map provider hook.
 *
 * @returns The active provider plus an availability flag for fallback UI.
 */
export function useMapProvider(): UseMapProvider {
  return {
    provider: seam.get(),
    isAvailable: seam.isRegistered(),
  }
}
