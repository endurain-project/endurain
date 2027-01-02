/**
 * Concrete MapLibre implementation of the {@link MapProvider} seam. Registered during bootstrap via `setMapProvider`;
 * kept out of the composables layer so the seam stays dependency-free and minimal builds can omit MapLibre entirely.
 *
 * The pure helpers are exported so the seam to GeoJSON translation can be unit-tested without a real map. The overview
 * map of many tracks lives in `mapLibreOverviewMap.ts`.
 */
import { LngLatBounds, Marker, type Point } from 'maplibre-gl'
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
  MapProvider,
  MapRenderOptions,
  MapTrack,
} from '@/composables/useMapProvider'

import { MAP_PIN_SIZE_PX } from '@/composables/useMapProvider'
import { themeColor } from '@/lib/themeColor'
import {
  createBaseMap,
  setSourceData,
  withOverlay,
  ZOOM_OFFSET,
  type MapBackgroundConfig,
  type MapData,
} from './mapLibreMap'
import { mountMapLibreOverview } from './mapLibreOverviewMap'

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
/** Opacity of the route a draft trim would cut away, drawn behind the kept stretch. */
const FADING_TRACK_OPACITY = 0.25
/** Line weight of the highlighted part of a track, and of the outline that sets it off the map. */
const HIGHLIGHT_WEIGHT = 6
const HIGHLIGHT_OUTLINE_WEIGHT = 10
/** The margin kept around what a map is fitted to, in pixels. */
const FIT_PADDING = 24
/** Radius of a heatmap dot, in cells: neighbouring cells blend and the ones beyond them do not. */
const HEAT_RADIUS_CELLS = 2
/** Brings a row of cells of full weight, as a street gives, to the top of the colour ramp. */
const HEAT_INTENSITY = 1.5
/** Ids of the source of a single-activity map and of the layers that draw it. */
const TRACK = 'endurain-track'
const LINES = 'endurain-lines'
const MARKERS = 'endurain-markers'
/** Id of the source and layer of a heatmap. */
const HEAT = 'endurain-heat'

/**
 * Converts a track to GeoJSON: a line per line of two points or more, the muted ones first so the subject lies on top of them,
 * and a point per start/finish marker. A draft trim preview fades every unmuted line behind the stretch it keeps; a
 * highlighted part lies over the lines, which are all faded then.
 *
 * @param track - The track to convert.
 * @param highlight - The part of it to stress, if any.
 * @returns The features, with the colour, weight and opacity each is drawn with.
 */
export function trackFeatures(track: MapTrack, highlight?: MapOverviewLine | null): MapData {
  const lines = [
    ...track.lines.filter((line) => line.muted),
    ...track.lines.filter((line) => !line.muted),
  ].filter((line) => line.points.length > 1)
  const preview = track.preview && track.preview.length > 1 ? track.preview : null
  const drawn = lines.flatMap(({ points, color, muted }) => {
    const line = {
      points,
      color,
      width: muted ? MUTED_TRACK_WEIGHT : TRACK_WEIGHT,
      opacity:
        muted || highlight ? MUTED_TRACK_OPACITY : preview && !muted ? FADING_TRACK_OPACITY : 1,
    }
    return preview && !muted
      ? [line, { points: preview, color, width: TRACK_WEIGHT, opacity: 1 }]
      : [line]
  })
  if (highlight) {
    const { points, color } = highlight
    drawn.push(
      { points, color: themeColor('--card'), width: HIGHLIGHT_OUTLINE_WEIGHT, opacity: 1 },
      { points, color, width: HIGHLIGHT_WEIGHT, opacity: 1 },
    )
  }
  const markers: [GeoPoint | undefined, string][] = [
    [track.start, START_MARKER_COLOR],
    [track.finish, FINISH_MARKER_COLOR],
  ]
  return {
    type: 'FeatureCollection',
    features: [
      ...drawn.map(({ points, ...properties }) => ({
        type: 'Feature' as const,
        properties,
        geometry: {
          type: 'LineString' as const,
          coordinates: points.map(({ lat, lng }) => [lng, lat]),
        },
      })),
      ...markers.flatMap(([point, color]) =>
        point
          ? {
              type: 'Feature' as const,
              properties: { color },
              geometry: { type: 'Point' as const, coordinates: [point.lng, point.lat] },
            }
          : [],
      ),
    ],
  }
}

/**
 * Computes the bounding box a track's map is fitted to: the points of its lines that are not muted (of every line when
 * all of them are muted) and its markers.
 *
 * @param track - The track to bound.
 * @returns The box, or `null` when the track is empty.
 */
export function boundsOf(track: MapTrack): LngLatBounds | null {
  const subject = track.lines.filter((line) => !line.muted)
  const bounds = new LngLatBounds()
  for (const line of subject.length > 0 ? subject : track.lines) {
    for (const { lat, lng } of line.points) {
      bounds.extend([lng, lat])
    }
  }
  for (const marker of [track.start, track.finish]) {
    if (marker) {
      bounds.extend([marker.lng, marker.lat])
    }
  }
  return bounds.isEmpty() ? null : bounds
}

/**
 * Converts seam {@link HeatPoint}s to GeoJSON.
 *
 * @param points - Weighted points to convert.
 * @returns A point feature per heat point, with its weight.
 */
export function heatFeatures(points: readonly HeatPoint[]): MapData {
  return {
    type: 'FeatureCollection',
    features: points.map(({ lat, lng, weight }) => ({
      type: 'Feature',
      properties: { weight },
      geometry: { type: 'Point', coordinates: [lng, lat] },
    })),
  }
}

/**
 * Creates a MapLibre-backed map provider.
 *
 * @param config - The background the maps are drawn on.
 * @returns A {@link MapProvider} ready to register via `setMapProvider`.
 */
export function createMapLibreMapProvider(config: MapBackgroundConfig): MapProvider {
  return {
    name: 'maplibre',
    mount(target: HTMLElement, options: MapRenderOptions): MapInstance {
      let current = options
      let pins: Marker[] = []
      const map = createBaseMap(
        target,
        config,
        {
          sources: {
            [TRACK]: { type: 'geojson', data: trackFeatures(current.track, current.highlight) },
          },
          layers: [
            {
              id: LINES,
              type: 'line',
              source: TRACK,
              filter: ['==', ['geometry-type'], 'LineString'],
              layout: { 'line-cap': 'round', 'line-join': 'round' },
              paint: {
                'line-color': ['get', 'color'],
                'line-width': ['get', 'width'],
                'line-opacity': ['get', 'opacity'],
              },
            },
            {
              id: MARKERS,
              type: 'circle',
              source: TRACK,
              filter: ['==', ['geometry-type'], 'Point'],
              paint: {
                'circle-color': ['get', 'color'],
                'circle-radius': 6,
                'circle-stroke-color': themeColor('--card'),
                'circle-stroke-width': 3,
              },
            },
          ],
        },
        options.interactive ?? true,
      )

      /** Fits the viewport to the current track, or shows the world when it is empty. */
      const fit = (animate: boolean): void => {
        const bounds = boundsOf(current.track)
        if (bounds) {
          map.fitBounds(bounds, { padding: FIT_PADDING, linear: true, animate })
        } else {
          map.jumpTo({ center: [0, 0], zoom: 2 - ZOOM_OFFSET })
        }
      }

      /** Draws the pins that do not cover an earlier one at the current zoom. */
      const drawPins = (): void => {
        for (const pin of pins) {
          pin.remove()
        }
        pins = []
        const taken: Point[] = []
        for (const { id, point, label, content } of current.pins ?? []) {
          const at = map.project(point)
          if (taken.some((other) => Math.hypot(other.x - at.x, other.y - at.y) < MAP_PIN_SIZE_PX)) {
            continue
          }
          taken.push(at)
          // What a pin does can be done from outside the map, so it adds no stop for the keyboard.
          const element = document.createElement('div')
          element.className = 'cursor-pointer'
          element.title = label
          render(content(), element)
          element.addEventListener('mouseenter', () => current.onPinHover?.(id))
          element.addEventListener('mouseleave', () => current.onPinHover?.(null))
          element.addEventListener('click', () => current.onPinSelect?.(id))
          pins.push(new Marker({ element }).setLngLat(point).addTo(map))
        }
      }

      fit(false)
      drawPins()
      map.on('zoomend', drawPins)

      return {
        update(next: MapRenderOptions): void {
          const previous = current
          current = next
          const trackChanged = next.track !== previous.track
          if (trackChanged || next.highlight !== previous.highlight) {
            setSourceData(map, TRACK, trackFeatures(next.track, next.highlight))
          }
          if (trackChanged && (next.fitOnUpdate ?? true)) {
            fit(false)
          }
          if (trackChanged || next.pins !== previous.pins) {
            drawPins()
          }
        },
        recenter(): void {
          fit(true)
        },
        destroy(): void {
          map.remove()
        },
      }
    },
    mountHeatmap(target: HTMLElement, options: HeatmapRenderOptions): HeatmapInstance {
      const map = createBaseMap(target, config, {
        sources: { [HEAT]: { type: 'geojson', data: heatFeatures([]) } },
        layers: [
          {
            id: HEAT,
            type: 'heatmap',
            source: HEAT,
            paint: {
              'heatmap-weight': ['get', 'weight'],
              'heatmap-intensity': HEAT_INTENSITY,
              'heatmap-color': [
                'interpolate',
                ['linear'],
                ['heatmap-density'],
                0,
                // The first colour without its opacity: `transparent` is black, which greys the edge of every dot.
                `${themeColor('--color-info')}00`,
                0.2,
                themeColor('--color-info'),
                0.5,
                themeColor('--color-brand'),
                0.8,
                themeColor('--color-effort'),
                1,
                themeColor('--color-hr'),
              ],
            },
          },
        ],
      })
      map.jumpTo({ center: [0, 0], zoom: 2 - ZOOM_OFFSET })

      /** Reports the visible viewport, on the main copy of the world: the one the points are asked for. */
      const emitViewport = (): void => {
        const bounds = map.getBounds()
        const centre = map.getCenter()
        const shift = centre.wrap().lng - centre.lng
        options.onViewportChange({
          zoom: map.getZoom() + ZOOM_OFFSET,
          west: bounds.getWest() + shift,
          south: bounds.getSouth(),
          east: bounds.getEast() + shift,
          north: bounds.getNorth(),
        })
      }
      map.on('moveend', emitViewport)
      emitViewport()

      return {
        setPoints(points: HeatPoint[], cellSizePx: number): void {
          setSourceData(map, HEAT, heatFeatures(points))
          // The cells belong to a whole zoom level; between levels a dot grows and shrinks with the map under it.
          const zoom = Math.round(map.getZoom() + ZOOM_OFFSET) - ZOOM_OFFSET
          const radius = cellSizePx * HEAT_RADIUS_CELLS
          withOverlay(map, HEAT, () =>
            map.setPaintProperty(HEAT, 'heatmap-radius', [
              'interpolate',
              ['exponential', 2],
              ['zoom'],
              zoom - 1,
              radius / 2,
              zoom + 1,
              radius * 2,
            ]),
          )
        },
        fitBounds([[south, west], [north, east]]): void {
          map.fitBounds([west, south, east, north], { padding: FIT_PADDING, animate: false })
        },
        destroy(): void {
          map.remove()
        },
      }
    },
    mountOverview(target: HTMLElement, options: MapOverviewOptions): MapOverviewInstance {
      return mountMapLibreOverview(target, options, config)
    },
  }
}
