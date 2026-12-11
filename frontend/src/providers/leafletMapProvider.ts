/**
 * Concrete Leaflet implementation of the {@link MapProvider} seam. Registered
 * during bootstrap so Activity and Home surfaces can render GPS tracks and the
 * heatmap can render route density. Kept behind the seam so minimal builds can
 * omit Leaflet entirely.
 *
 * The pure {@link toLatLngs}, {@link boundsOf} and {@link toHeatLatLngs} helpers
 * are exported so the seam → Leaflet data translation can be unit-tested without
 * a real map.
 */
import leaflet, {
  circleMarker,
  map as createMap,
  polyline,
  tileLayer,
  type HeatLatLngTuple,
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
  MapProvider,
  MapRenderOptions,
  MapTrack,
} from '@/composables/useMapProvider'

import { DEFAULT_MAP_CONFIG } from '@/features/config/defaults'
import { themeColor } from '@/lib/themeColor'

/** A latitude/longitude pair in Leaflet's expected `[lat, lng]` order. */
export type LatLngTuple = [number, number]

/** Tile-server configuration for the Leaflet provider. */
export interface LeafletMapProviderConfig {
  /** Tile URL template (supports Leaflet's `{s}`, `{z}`, `{x}`, `{y}`). */
  tileUrl?: string
  /** Attribution HTML shown in the map corner. */
  attribution?: string
  /** Maximum zoom level offered by the tile server. */
  maxZoom?: number
  /** Polyline colour for the rendered track. */
  trackColor?: string
}

const DEFAULT_MAX_ZOOM = 19
/** Brand teal track colour, from the `--color-brand` design token. */
const DEFAULT_TRACK_COLOR = themeColor('--color-brand')
/** Start-marker fill — the `--color-goal` design token (green). */
const START_MARKER_COLOR = themeColor('--color-goal')
/** Finish-marker fill — the `--color-hr` design token (red). */
const FINISH_MARKER_COLOR = themeColor('--color-hr')
/** Heatmap colour ramp, from rarely to most visited, built from the design tokens. */
const HEAT_GRADIENT = {
  0.2: themeColor('--color-info'),
  0.5: themeColor('--color-brand'),
  0.8: themeColor('--color-effort'),
  1: themeColor('--color-hr'),
}
/** Radius of one heatmap point, in screen pixels. */
const HEAT_RADIUS = 12
/** Extra blur around one heatmap point, in screen pixels. */
const HEAT_BLUR = 15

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
 * Computes the bounding box covering a track's points and markers.
 *
 * @param track - The track to bound.
 * @returns `[[south, west], [north, east]]`, or `null` when the track is empty.
 */
export function boundsOf(track: MapTrack): [LatLngTuple, LatLngTuple] | null {
  const points = [...track.points]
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
 * Builds a circular emphasis marker with a white border and coloured fill,
 * used for the start (green) and finish (red) points.
 *
 * @param point - The marker location.
 * @param color - The fill colour.
 * @returns A Leaflet circle-marker layer.
 */
function emphasisMarker(point: GeoPoint, color: string): Layer {
  return circleMarker([point.lat, point.lng], {
    radius: 7,
    color: '#ffffff',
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
  const trackColor = config.trackColor ?? DEFAULT_TRACK_COLOR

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

    // The page sends no Referer; tile servers such as OpenStreetMap require one, so the tile images set their own.
    tileLayer(tileUrl, {
      attribution,
      maxZoom,
      referrerPolicy: 'strict-origin-when-cross-origin',
    }).addTo(map)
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

        const linePoints = toLatLngs(track.points)
        if (linePoints.length > 0) {
          overlays.push(polyline(linePoints, { color: trackColor, weight: 4 }).addTo(map))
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
      const heat = leaflet
        .heatLayer(toHeatLatLngs(options.points), {
          radius: HEAT_RADIUS,
          blur: HEAT_BLUR,
          max: 1,
          maxZoom,
          gradient: HEAT_GRADIENT,
        })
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

      // Leaflet fires `moveend` after a zoom too, once the gesture has finished.
      map.on('moveend', emitViewport)
      emitViewport()

      return {
        setPoints(points: HeatPoint[]): void {
          heat.setLatLngs(toHeatLatLngs(points))
        },
        fitBounds(bounds: [[number, number], [number, number]]): void {
          map.fitBounds(bounds, { padding: [24, 24] })
        },
        destroy(): void {
          map.remove()
        },
      }
    },
  }
}
