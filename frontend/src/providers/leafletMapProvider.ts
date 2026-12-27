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
  divIcon,
  layerGroup,
  map as createMap,
  marker,
  polyline,
  tileLayer,
  Util,
  type HeatLatLngTuple,
  type HeatLayer,
  type Map as LeafletMap,
  type Path,
  type Point,
  type Polyline,
} from 'leaflet'
// Leaflet.heat attaches `heatLayer` to the global `L` that Leaflet's bundle defines, so it is imported after Leaflet
// and called through Leaflet's default export, the same live object.
import 'leaflet.heat'
import 'leaflet/dist/leaflet.css'
import { render } from 'vue'

import type {
  GeoPoint,
  HeatmapInstance,
  HeatmapRenderOptions,
  HeatPoint,
  MapInstance,
  MapOverviewInstance,
  MapOverviewLine,
  MapOverviewOptions,
  MapPin,
  MapProvider,
  MapRenderOptions,
  MapTrack,
} from '@/composables/useMapProvider'

import { MAP_PIN_SIZE_PX } from '@/composables/useMapProvider'
import { themeColor } from '@/lib/themeColor'
import { mountLeafletOverview } from './leafletOverviewMap'

/** A latitude/longitude pair in Leaflet's expected `[lat, lng]` order. */
export type LatLngTuple = [number, number]

/** Tile-server configuration for the Leaflet provider. */
export interface LeafletMapProviderConfig {
  /** Tile URL template (supports Leaflet's `{s}`, `{z}`, `{x}`, `{y}`). */
  tileUrl: string
  /** Attribution HTML shown in the map corner. */
  attribution: string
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
/** Line weight of the highlighted part of a track, and of the outline that sets it off the map. */
const HIGHLIGHT_WEIGHT = 6
const HIGHLIGHT_OUTLINE_WEIGHT = 10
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
function emphasisMarker(point: GeoPoint, color: string): Path {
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
 * @param config - The tile server the maps are drawn with.
 * @returns A {@link MapProvider} ready to register via `setMapProvider`.
 */
export function createLeafletMapProvider(config: LeafletMapProviderConfig): MapProvider {
  const { tileUrl, attribution } = config
  const maxZoom = config.maxZoom ?? DEFAULT_MAX_ZOOM

  /** Adds the configured tile layer to a map. */
  const addTiles = (map: LeafletMap): void => {
    // The page sends no Referer; tile servers such as OpenStreetMap require one, so the tile images set their own.
    tileLayer(tileUrl, {
      attribution,
      maxZoom,
      referrerPolicy: 'strict-origin-when-cross-origin',
    }).addTo(map)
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

      let current = options
      let lines: Polyline[] = []
      let ends: Path[] = []
      const highlight = layerGroup().addTo(map)
      const pins = layerGroup().addTo(map)

      /** Re-fits the viewport to a track's bounds (or the world when empty). */
      const fit = (track: MapTrack): void => {
        const bounds = boundsOf(track)
        if (bounds) {
          map.fitBounds(bounds, { padding: [24, 24] })
        } else {
          map.setView([0, 0], 2)
        }
      }

      const drawTrack = ({ track }: MapRenderOptions): void => {
        for (const layer of [...lines, ...ends]) {
          map.removeLayer(layer)
        }
        lines = []
        ends = []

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
          lines.push(
            polyline(linePoints, {
              color: line.color,
              weight: line.muted ? MUTED_TRACK_WEIGHT : TRACK_WEIGHT,
              opacity: line.muted ? MUTED_TRACK_OPACITY : 1,
            }).addTo(map),
          )
        }
        if (track.start) {
          ends.push(emphasisMarker(track.start, START_MARKER_COLOR).addTo(map))
        }
        if (track.finish) {
          ends.push(emphasisMarker(track.finish, FINISH_MARKER_COLOR).addTo(map))
        }

        fit(track)
      }

      /** Fades the track and draws the highlighted part over it, under the start and finish markers. */
      const drawHighlight = (part: MapOverviewLine | null): void => {
        highlight.clearLayers()
        for (const line of lines) {
          const faded = part !== null || line.options.weight === MUTED_TRACK_WEIGHT
          line.setStyle({ opacity: faded ? MUTED_TRACK_OPACITY : 1 })
        }
        if (!part) {
          return
        }
        const points = toLatLngs(part.points)
        const shared = { interactive: false }
        highlight.addLayer(
          polyline(points, {
            ...shared,
            color: themeColor('--card'),
            weight: HIGHLIGHT_OUTLINE_WEIGHT,
          }),
        )
        highlight.addLayer(
          polyline(points, { ...shared, color: part.color, weight: HIGHLIGHT_WEIGHT }),
        )
        for (const end of ends) {
          end.bringToFront()
        }
      }

      /** Draws the pins that do not cover an earlier one at the current zoom. */
      const drawPins = (wanted: readonly MapPin[]): void => {
        pins.clearLayers()
        const zoom = map.getZoom()
        const taken: Point[] = []
        wanted.forEach((pin, index) => {
          const at = map.project([pin.point.lat, pin.point.lng], zoom)
          if (taken.some((other) => other.distanceTo(at) < MAP_PIN_SIZE_PX)) {
            return
          }
          taken.push(at)
          const content = document.createElement('div')
          render(pin.content(), content)
          pins.addLayer(
            marker([pin.point.lat, pin.point.lng], {
              icon: divIcon({
                html: content,
                className: '',
                iconSize: [MAP_PIN_SIZE_PX, MAP_PIN_SIZE_PX],
              }),
              title: pin.label,
              // What a pin does can be done from outside the map, so it adds no stop for the keyboard.
              keyboard: false,
              zIndexOffset: -index,
            })
              .on('mouseover', () => current.onPinHover?.(pin.id))
              .on('mouseout', () => current.onPinHover?.(null))
              .on('click', () => current.onPinSelect?.(pin.id)),
          )
        })
      }

      drawTrack(options)
      drawHighlight(options.highlight ?? null)
      drawPins(options.pins ?? [])
      map.on('zoomend', () => drawPins(current.pins ?? []))

      return {
        update(next: MapRenderOptions): void {
          const previous = current
          current = next
          const trackChanged = next.track !== previous.track
          if (trackChanged) {
            drawTrack(next)
          }
          if (trackChanged || next.highlight !== previous.highlight) {
            drawHighlight(next.highlight ?? null)
          }
          if (trackChanged || next.pins !== previous.pins) {
            drawPins(next.pins ?? [])
          }
        },
        recenter(): void {
          fit(current.track)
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
