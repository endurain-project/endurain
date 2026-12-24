/**
 * Concrete Leaflet implementation of the {@link MapProvider} seam. Registered
 * during bootstrap so Activity and Home surfaces can render GPS tracks and the
 * heatmap can render route density. Kept behind the seam so minimal builds can
 * omit Leaflet entirely.
 *
 * The pure {@link toLatLngs}, {@link boundsOf} and {@link toHeatLatLngs} helpers
 * are exported so the seam → Leaflet data translation can be unit-tested without
 * a real map. The overview map of many tracks lives in `leafletOverviewMap.ts`.
 */
import leaflet, {
  circleMarker,
  map as createMap,
  polyline,
  tileLayer,
  Util,
  type HeatLatLngTuple,
  type HeatLayer,
  type Layer,
  type Map as LeafletMap,
} from 'leaflet'
// Leaflet.heat attaches `heatLayer` to the global `L` that Leaflet's bundle defines, so it is imported after Leaflet
// and called through Leaflet's default export, the same live object.
import 'leaflet.heat'
import 'leaflet/dist/leaflet.css'

import type {
  GeoPoint,
  HeatmapInstance,
  HeatmapRenderOptions,
  HeatPoint,
  MapInstance,
  MapOverviewInstance,
  MapOverviewOptions,
  MapProvider,
  MapRenderOptions,
  MapTrack,
} from '@/composables/useMapProvider'

import type { MapConfig } from '@/features/config/types'

import { DEFAULT_MAP_CONFIG } from '@/features/config/defaults'
import { isMapStyleUrl } from '@/lib/mapStyle'
import { themeColor } from '@/lib/themeColor'
import { mountLeafletOverview } from './leafletOverviewMap'

/** A latitude/longitude pair in Leaflet's expected `[lat, lng]` order. */
export type LatLngTuple = [number, number]

/** Tile-server configuration for the Leaflet provider. */
export interface LeafletMapProviderConfig {
  /** Tile URL template (supports Leaflet's `{s}`, `{z}`, `{x}`, `{y}`), or the URL of a MapLibre style. */
  tileUrl?: string
  /** Attribution HTML shown in the map corner. */
  attribution?: string
  /** Maximum zoom level offered by the tile server. */
  maxZoom?: number
}

const DEFAULT_MAX_ZOOM = 19
/** Start-marker fill — the `--color-goal` design token (green). */
const START_MARKER_COLOR = themeColor('--color-goal')
/** Finish-marker fill — the `--color-hr` design token (red). */
const FINISH_MARKER_COLOR = themeColor('--color-hr')
/** Line weight of a line of a single-activity map. */
const TRACK_WEIGHT = 4
/** Line weight of a muted line: the other legs on one leg's page. */
const MUTED_TRACK_WEIGHT = 3
/** Opacity of a muted line. */
const MUTED_TRACK_OPACITY = 0.35
/** Heatmap colour ramp, from rarely to most visited, built from the design tokens. */
const HEAT_GRADIENT = {
  0.2: themeColor('--color-info'),
  0.5: themeColor('--color-brand'),
  0.8: themeColor('--color-effort'),
  1: themeColor('--color-hr'),
}
/** Radius of the solid part of a heatmap dot, in cells. */
const HEAT_RADIUS_CELLS = 1
/**
 * Width of the blur around a heatmap dot, in cells. Leaflet.heat adds up the points that fall in one square of half the
 * radius and blur together; the two make two cells, so that square is one cell and each cell keeps its own weight.
 */
const HEAT_BLUR_CELLS = 1

/** A heat layer with the pending redraw Leaflet.heat keeps on it and does not cancel when it is removed. */
type RedrawingHeatLayer = HeatLayer & { _frame?: number | null }

/**
 * Converts seam {@link GeoPoint}s to Leaflet `[lat, lng]` tuples.
 *
 * @param points - Coordinates to convert.
 * @returns Tuples in Leaflet order.
 */
export function toLatLngs(points: readonly GeoPoint[]): LatLngTuple[] {
  return points.map((point) => [point.lat, point.lng])
}

/**
 * Computes the bounding box a track's map is fitted to: the points of its lines that are not muted (of every line when
 * all of them are muted) and its markers.
 *
 * @param track - The track to bound.
 * @returns `[[south, west], [north, east]]`, or `null` when the track is empty.
 */
export function boundsOf(track: MapTrack): [LatLngTuple, LatLngTuple] | null {
  const subject = track.lines.filter((line) => !line.muted)
  const points = (subject.length > 0 ? subject : track.lines).flatMap((line) => line.points)
  if (track.start) {
    points.push(track.start)
  }
  if (track.finish) {
    points.push(track.finish)
  }
  const first = points[0]
  if (!first) {
    return null
  }

  let south = first.lat
  let north = first.lat
  let west = first.lng
  let east = first.lng
  for (const point of points) {
    south = Math.min(south, point.lat)
    north = Math.max(north, point.lat)
    west = Math.min(west, point.lng)
    east = Math.max(east, point.lng)
  }

  return [
    [south, west],
    [north, east],
  ]
}

/**
 * Converts seam {@link HeatPoint}s to Leaflet.heat `[lat, lng, intensity]` tuples.
 *
 * @param points - Weighted points to convert.
 * @returns Tuples in Leaflet.heat order.
 */
export function toHeatLatLngs(points: readonly HeatPoint[]): HeatLatLngTuple[] {
  return points.map((point) => [point.lat, point.lng, point.weight])
}

/**
 * Builds a circular emphasis marker with a coloured fill, used for the start
 * (green) and finish (red) points. Its border, in the theme's card colour, is
 * read when the marker is built, so it follows the theme the viewer switched to.
 *
 * @param point - The marker location.
 * @param color - The fill colour.
 * @returns A Leaflet circle-marker layer.
 */
function emphasisMarker(point: GeoPoint, color: string): Layer {
  return circleMarker([point.lat, point.lng], {
    radius: 7,
    color: themeColor('--card'),
    weight: 3,
    fillColor: color,
    fillOpacity: 1,
  })
}

/**
 * Creates a Leaflet-backed map provider.
 *
 * @param config - Optional tile-server overrides; defaults to OpenStreetMap.
 * @returns A {@link MapProvider} ready to register via `setMapProvider`.
 */
export function createLeafletMapProvider(config: LeafletMapProviderConfig = {}): MapProvider {
  const tileUrl = config.tileUrl ?? DEFAULT_MAP_CONFIG.tileUrl
  const attribution = config.attribution ?? DEFAULT_MAP_CONFIG.attribution
  const maxZoom = config.maxZoom ?? DEFAULT_MAX_ZOOM

  /** Adds a layer of raster tiles to a map. */
  const addRasterTiles = (map: LeafletMap, source: Readonly<MapConfig>): void => {
    // The page sends no Referer; tile servers such as OpenStreetMap require one, so the tile images set their own.
    tileLayer(source.tileUrl, {
      attribution: source.attribution,
      maxZoom,
      referrerPolicy: 'strict-origin-when-cross-origin',
    }).addTo(map)
  }

  let styleModule: Promise<typeof import('./mapStyleLayer')> | undefined
  /** Loads MapLibre when the first map needs it, so the pages without a map and the charts do not wait for it. */
  const loadStyleModule = (): Promise<typeof import('./mapStyleLayer')> =>
    (styleModule ??= document.createElement('canvas').getContext('webgl2')
      ? import('./mapStyleLayer')
      : Promise.reject(new Error('MapLibre needs WebGL 2')))

  /** Adds the configured background to a map; a style that cannot be drawn gives way to the default tiles. */
  const addTiles = (map: LeafletMap): void => {
    if (!isMapStyleUrl(tileUrl)) {
      addRasterTiles(map, { tileUrl, attribution })
      return
    }
    map.setMaxZoom(maxZoom)
    let removed = false
    map.on('unload', () => (removed = true))
    const addDefaultTiles = (): void => {
      if (!removed) {
        addRasterTiles(map, DEFAULT_MAP_CONFIG)
      }
    }
    loadStyleModule().then(({ addStyleLayer }) => {
      if (!removed) {
        addStyleLayer(map, tileUrl, attribution, addDefaultTiles)
      }
    }, addDefaultTiles)
  }

  /**
   * Creates a map with the configured tile layer.
   *
   * @param target - Element the map is mounted into.
   * @param interactive - Whether the map responds to pan and zoom.
   * @returns The Leaflet map.
   */
  const baseMap = (target: HTMLElement, interactive: boolean): LeafletMap => {
    const map = createMap(target, {
      attributionControl: true,
      zoomControl: interactive,
      dragging: interactive,
      scrollWheelZoom: interactive,
      keyboard: interactive,
    })
    addTiles(map)
    return map
  }

  return {
    name: 'leaflet',
    mount(target: HTMLElement, options: MapRenderOptions): MapInstance {
      const interactive = options.interactive ?? true
      const map = baseMap(target, interactive)

      let overlays: Layer[] = []
      let currentTrack: MapTrack = options.track

      /** Re-fits the viewport to a track's bounds (or the world when empty). */
      const fit = (track: MapTrack): void => {
        const bounds = boundsOf(track)
        if (bounds) {
          map.fitBounds(bounds, { padding: [24, 24] })
        } else {
          map.setView([0, 0], 2)
        }
      }

      const draw = (track: MapTrack): void => {
        currentTrack = track
        for (const layer of overlays) {
          map.removeLayer(layer)
        }
        overlays = []

        // The muted lines are drawn first, so the subject lies on top of them.
        const ordered = [
          ...track.lines.filter((line) => line.muted),
          ...track.lines.filter((line) => !line.muted),
        ]
        for (const line of ordered) {
          const linePoints = toLatLngs(line.points)
          if (linePoints.length === 0) {
            continue
          }
          overlays.push(
            polyline(linePoints, {
              color: line.color,
              weight: line.muted ? MUTED_TRACK_WEIGHT : TRACK_WEIGHT,
              opacity: line.muted ? MUTED_TRACK_OPACITY : 1,
            }).addTo(map),
          )
        }
        if (track.start) {
          overlays.push(emphasisMarker(track.start, START_MARKER_COLOR).addTo(map))
        }
        if (track.finish) {
          overlays.push(emphasisMarker(track.finish, FINISH_MARKER_COLOR).addTo(map))
        }

        fit(track)
      }

      draw(options.track)

      return {
        update(next: MapRenderOptions): void {
          draw(next.track)
        },
        recenter(): void {
          fit(currentTrack)
        },
        destroy(): void {
          map.remove()
        },
      }
    },
    mountHeatmap(target: HTMLElement, options: HeatmapRenderOptions): HeatmapInstance {
      const map = baseMap(target, true)
      map.setView([0, 0], 2)
      // Leaflet.heat halves every weight for each zoom below `maxZoom`. The weights already belong to the zoom shown, so
      // the lowest zoom leaves them as they are.
      const heat: RedrawingHeatLayer = leaflet
        .heatLayer([], { max: 1, maxZoom: 0, gradient: HEAT_GRADIENT })
        .addTo(map)

      /** Reports the visible viewport to the caller. */
      const emitViewport = (): void => {
        const bounds = map.getBounds()
        options.onViewportChange({
          zoom: map.getZoom(),
          west: bounds.getWest(),
          south: bounds.getSouth(),
          east: bounds.getEast(),
          north: bounds.getNorth(),
        })
      }

      /**
       * Brings the map back to the main copy of the world, the only one with heat, when its centre has left it, and
       * reports the viewport otherwise: bringing it back ends in another `moveend`.
       */
      const settle = (): void => {
        const centre = map.getCenter()
        if (Math.abs(centre.lng) <= 180) {
          emitViewport()
        } else {
          map.setView(centre.wrap(), map.getZoom(), { animate: false })
        }
      }

      // Leaflet fires `moveend` after a zoom too, once the gesture has finished.
      map.on('moveend', settle)
      emitViewport()

      return {
        setPoints(points: HeatPoint[], cellSizePx: number): void {
          heat.setOptions({
            radius: cellSizePx * HEAT_RADIUS_CELLS,
            blur: cellSizePx * HEAT_BLUR_CELLS,
          })
          heat.setLatLngs(toHeatLatLngs(points))
        },
        fitBounds(bounds: [[number, number], [number, number]]): void {
          map.fitBounds(bounds, { padding: [24, 24] })
        },
        destroy(): void {
          if (heat._frame) {
            Util.cancelAnimFrame(heat._frame)
          }
          map.remove()
        },
      }
    },
    mountOverview(target: HTMLElement, options: MapOverviewOptions): MapOverviewInstance {
      return mountLeafletOverview(target, options, addTiles)
    },
  }
}
