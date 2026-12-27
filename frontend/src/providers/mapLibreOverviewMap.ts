/**
 * The MapLibre provider's overview map: many tracks on one map. A track may have several lines in their own colours,
 * one per leg of a multisport activity, and is drawn, picked and counted as one. Unless dots are turned off, a track
 * too small to read at the current zoom is drawn as a dot instead of its lines, and nearby dots merge into a bubble
 * counting their tracks, so a lone activity far from the others stays visible when the map is zoomed out.
 *
 * The pure {@link clusterPoints} helper is exported so the grouping can be unit-tested without a real map.
 */
import { LngLatBounds, Marker, type LineLayerSpecification, type PointLike } from 'maplibre-gl'

import type {
  GeoPoint,
  MapOverviewInstance,
  MapOverviewOptions,
  MapOverviewTrack,
} from '@/composables/useMapProvider'

import { themeColor } from '@/lib/themeColor'
import { formatNumber } from '@/utils/formatNumber'
import {
  createBaseMap,
  setSourceData,
  withOverlay,
  ZOOM_OFFSET,
  type MapBackgroundConfig,
  type MapData,
} from './mapLibreMap'

/** How close to a track, in screen pixels, a click selects it. */
const SELECT_TOLERANCE_PX = 8
/** The on-screen extent, in pixels, from which a track is drawn as a line rather than a dot. */
const READABLE_TRACK_PX = 24
/** How close together, in pixels, dots are merged into one bubble. */
const CLUSTER_RADIUS_PX = 40
/** The deepest zoom a fit to tracks goes to, so a short track is not shown at street level. */
const FIT_MAX_ZOOM = 15 - ZOOM_OFFSET
/** The margin kept around fitted tracks, in pixels. */
const FIT_PADDING = 32
/** Line weight of an overview track. */
const OVERVIEW_WEIGHT = 3
/** Line weight of a highlighted or hovered overview track. */
const HIGHLIGHT_WEIGHT = 5
/** Opacity of an overview track while no track is highlighted. */
const OVERVIEW_OPACITY = 0.8
/** Opacity of the tracks and dots left out of the highlight. */
const DIMMED_OPACITY = 0.25
/** Radius of a dot, and of a highlighted one, in pixels. */
const DOT_RADIUS = 5
const HIGHLIGHT_DOT_RADIUS = 7
/** Bubble diameters, as classes, for fewer than 10, fewer than 100, and more tracks. */
const BUBBLE_SIZES = ['size-7', 'size-8.5', 'size-10'] as const
/** The bubble's look. */
const BUBBLE_CLASS =
  'flex cursor-pointer items-center justify-center rounded-full border-2 border-card bg-primary font-sans text-meta font-medium text-primary-foreground tabular-nums outline-none focus-visible:ring-3 focus-visible:ring-ring/50'
/** Ids of the sources and of the layers that draw them. */
const TRACKS = 'endurain-tracks'
const EMPHASISED = 'endurain-emphasised'
const DOTS = 'endurain-dots'

/**
 * Gathers points into groups, greedily: each point not yet in a group starts one and takes every other ungrouped
 * point within `radius` of it. A grid of cells `radius` wide keeps each lookup to the cells around the point.
 *
 * @param points - The points, in pixels.
 * @param radius - The largest distance from a group's first point to any other of its points, in pixels.
 * @returns The groups as indices into `points`, each point in exactly one group.
 */
export function clusterPoints(
  points: ReadonlyArray<{ x: number; y: number }>,
  radius: number,
): number[][] {
  const cellOf = (value: number): number => Math.floor(value / radius)
  const cells = new Map<string, number[]>()
  points.forEach((at, index) => {
    const key = `${cellOf(at.x)}:${cellOf(at.y)}`
    const cell = cells.get(key)
    if (cell) {
      cell.push(index)
    } else {
      cells.set(key, [index])
    }
  })

  const grouped = new Uint8Array(points.length)
  const groups: number[][] = []
  points.forEach((seed, index) => {
    if (grouped[index]) {
      return
    }
    grouped[index] = 1
    const group = [index]
    const column = cellOf(seed.x)
    const row = cellOf(seed.y)
    for (let x = column - 1; x <= column + 1; x++) {
      for (let y = row - 1; y <= row + 1; y++) {
        for (const other of cells.get(`${x}:${y}`) ?? []) {
          const candidate = points[other]
          if (
            !grouped[other] &&
            candidate &&
            Math.hypot(candidate.x - seed.x, candidate.y - seed.y) <= radius
          ) {
            grouped[other] = 1
            group.push(other)
          }
        }
      }
    }
    groups.push(group)
  })
  return groups
}

/**
 * The points of a track's lines with their longitudes continued across the 180th meridian, so a track that crosses it
 * is the short crossing it is and not a line around the world. The track's middle stays between -180 and 180.
 *
 * @param track - The track.
 * @returns The points of each of its lines.
 */
function continuousPoints(track: MapOverviewTrack): GeoPoint[][] {
  let turn = 0
  let previous: number | null = null
  let west = Infinity
  let east = -Infinity
  const lines = track.lines.map((line) =>
    line.points.map(({ lat, lng }) => {
      if (previous !== null && Math.abs(lng - previous) > 180) {
        turn += lng > previous ? -360 : 360
      }
      previous = lng
      west = Math.min(west, lng + turn)
      east = Math.max(east, lng + turn)
      return { lat, lng: lng + turn }
    }),
  )
  const middle = (west + east) / 2
  const shift = middle < -180 ? 360 : middle > 180 ? -360 : 0
  return shift === 0
    ? lines
    : lines.map((points) => points.map(({ lat, lng }) => ({ lat, lng: lng + shift })))
}

/**
 * One track the map knows, with what is derived from it once.
 *
 * @property track - The track as last given.
 * @property points - The points of each of its lines, continuous across the 180th meridian.
 * @property bounds - The bounding box of all its lines.
 */
interface Entry {
  track: MapOverviewTrack
  points: GeoPoint[][]
  bounds: LngLatBounds
}

/**
 * Derives what the map needs of a track.
 *
 * @param track - The track.
 * @returns Its entry, or `null` when its lines have no point.
 */
function entryOf(track: MapOverviewTrack): Entry | null {
  const points = continuousPoints(track)
  const bounds = new LngLatBounds()
  for (const { lat, lng } of points.flat()) {
    bounds.extend([lng, lat])
  }
  return bounds.isEmpty() ? null : { track, points, bounds }
}

/**
 * The box around several tracks.
 *
 * @param entries - The tracks.
 * @returns The box, empty when there are none.
 */
function boundsAround(entries: readonly Entry[]): LngLatBounds {
  const bounds = new LngLatBounds()
  for (const entry of entries) {
    bounds.extend(entry.bounds)
  }
  return bounds
}

/**
 * Converts tracks to GeoJSON.
 *
 * @param entries - The tracks.
 * @returns A line feature per line of each track, with the track's id and the line's colour.
 */
function lineFeatures(entries: readonly Entry[]): MapData {
  return {
    type: 'FeatureCollection',
    features: entries.flatMap(({ track, points }) =>
      track.lines.map(({ color }, index) => ({
        type: 'Feature' as const,
        properties: { id: track.id, color },
        geometry: {
          type: 'LineString' as const,
          coordinates: (points[index] ?? []).map(({ lat, lng }) => [lng, lat]),
        },
      })),
    ),
  }
}

/** A layer that draws the tracks of the source of the same id as lines in their own colours. */
function lineLayer(id: string, width: number, opacity: number): LineLayerSpecification {
  return {
    id,
    type: 'line',
    source: id,
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ['get', 'color'], 'line-width': width, 'line-opacity': opacity },
  }
}

/**
 * Mounts an overview map of many tracks, fitted to them.
 *
 * @param target - The element to render into.
 * @param options - The tracks, the highlight and the callbacks.
 * @param config - The background the map is drawn on.
 * @returns The handle to update, recenter and destroy the map.
 */
export function mountMapLibreOverview(
  target: HTMLElement,
  options: MapOverviewOptions,
  config: MapBackgroundConfig,
): MapOverviewInstance {
  const empty: MapData = { type: 'FeatureCollection', features: [] }
  const map = createBaseMap(target, config, {
    sources: {
      [TRACKS]: { type: 'geojson', data: empty },
      [EMPHASISED]: { type: 'geojson', data: empty },
      [DOTS]: { type: 'geojson', data: empty },
    },
    layers: [
      lineLayer(TRACKS, OVERVIEW_WEIGHT, OVERVIEW_OPACITY),
      lineLayer(EMPHASISED, HIGHLIGHT_WEIGHT, 1),
      {
        id: DOTS,
        type: 'circle',
        source: DOTS,
        paint: {
          'circle-color': ['get', 'color'],
          'circle-radius': ['get', 'radius'],
          'circle-opacity': ['get', 'opacity'],
          'circle-stroke-width': 2,
          'circle-stroke-opacity': ['get', 'opacity'],
        },
      },
    ],
  })

  let current = options
  /** The current tracks. */
  let shown: Entry[] = []
  /** The tracks drawn as lines at the current zoom. */
  let lines: Entry[] = []
  /** The tracks drawn as dots at the current zoom. */
  let dots: Entry[] = []
  /** The bubbles drawn at the current zoom. */
  let bubbles: { marker: Marker; members: Entry[] }[] = []
  /** The ids of the tracks under the pointer. */
  let hovered: string[] = []

  /** Fits the viewport to the current tracks, or shows the world when there are none. */
  const fit = (animate: boolean): void => {
    const bounds = boundsAround(shown)
    if (bounds.isEmpty()) {
      map.jumpTo({ center: [0, 0], zoom: 2 - ZOOM_OFFSET })
    } else {
      map.fitBounds(bounds, { padding: FIT_PADDING, maxZoom: FIT_MAX_ZOOM, linear: true, animate })
    }
  }

  /** Zooms in on a group of tracks, or selects them when the map cannot zoom in any further. */
  const zoomTo = (members: readonly Entry[]): void => {
    const bounds = boundsAround(members)
    const zoom = map.cameraForBounds(bounds, { padding: FIT_PADDING })?.zoom ?? 0
    // A fit lands a rounding error away from the zoom it computed.
    if (zoom > map.getZoom() + 0.01) {
      map.fitBounds(bounds, { padding: FIT_PADDING, linear: true })
    } else {
      current.onSelect(members.map((member) => member.track.id))
    }
  }

  /**
   * Draws the highlighted and hovered tracks over the others. They have a source of their own, because a change to the
   * source of every track, or to a filter on it, makes MapLibre build every track again.
   */
  const emphasise = (): void => {
    const ids = new Set([...current.highlighted, ...hovered])
    setSourceData(map, EMPHASISED, lineFeatures(lines.filter(({ track }) => ids.has(track.id))))
  }

  /** Applies the current highlight and theme to the lines and dots. */
  const restyle = (): void => {
    const { highlighted } = current
    withOverlay(map, TRACKS, () =>
      map.setPaintProperty(
        TRACKS,
        'line-opacity',
        highlighted.size > 0 ? DIMMED_OPACITY : OVERVIEW_OPACITY,
      ),
    )
    emphasise()
    withOverlay(map, DOTS, () =>
      map.setPaintProperty(DOTS, 'circle-stroke-color', themeColor('--card')),
    )
    setSourceData(map, DOTS, {
      type: 'FeatureCollection',
      features: dots.map(({ track: { id, color }, bounds }) => ({
        type: 'Feature',
        properties: {
          id,
          color,
          radius: highlighted.has(id) ? HIGHLIGHT_DOT_RADIUS : DOT_RADIUS,
          opacity: highlighted.size > 0 && !highlighted.has(id) ? DIMMED_OPACITY : 1,
        },
        geometry: { type: 'Point', coordinates: bounds.getCenter().toArray() },
      })),
    })
  }

  /** Adds the bubble of a group of tracks at the middle of their dots. */
  const addBubble = (members: Entry[], at: { x: number; y: number }): void => {
    const count = members.length
    const element = document.createElement('button')
    element.type = 'button'
    element.className = `${BUBBLE_CLASS} ${BUBBLE_SIZES[count < 10 ? 0 : count < 100 ? 1 : 2]}`
    element.textContent = formatNumber(count)
    element.title = current.clusterLabel(count)
    element.setAttribute('aria-label', element.title)
    element.addEventListener('click', (event) => {
      // The bubble's own click, not one on the map under it.
      event.stopPropagation()
      zoomTo(members)
    })
    const marker = new Marker({ element }).setLngLat(map.unproject([at.x, at.y])).addTo(map)
    bubbles.push({ marker, members })
  }

  /**
   * Splits the current tracks into lines and dots for the current zoom, or draws them all as lines when dots are off,
   * and merges nearby dots into bubbles.
   */
  const layout = (): void => {
    const small: Entry[] = []
    const readable: Entry[] = []
    for (const entry of shown) {
      const southWest = map.project(entry.bounds.getSouthWest())
      const northEast = map.project(entry.bounds.getNorthEast())
      const extent = Math.max(northEast.x - southWest.x, southWest.y - northEast.y)
      const isReadable = !current.dots || extent >= READABLE_TRACK_PX
      ;(isReadable ? readable : small).push(entry)
    }
    if (
      readable.length !== lines.length ||
      readable.some((entry, index) => entry !== lines[index])
    ) {
      lines = readable
      setSourceData(map, TRACKS, lineFeatures(lines))
    }

    for (const { marker } of bubbles) {
      marker.remove()
    }
    bubbles = []
    dots = []
    const centres = small.map((entry) => map.project(entry.bounds.getCenter()))
    for (const group of clusterPoints(centres, CLUSTER_RADIUS_PX)) {
      const members = group.flatMap((index) => small[index] ?? [])
      if (members.length === 1) {
        dots.push(...members)
        continue
      }
      let x = 0
      let y = 0
      for (const index of group) {
        x += centres[index]?.x ?? 0
        y += centres[index]?.y ?? 0
      }
      addBubble(members, { x: x / group.length, y: y / group.length })
    }
    restyle()
  }

  /** Takes a new list of tracks. */
  const setTracks = (tracks: readonly MapOverviewTrack[]): void => {
    const known = new Map(shown.map((entry) => [entry.track, entry]))
    shown = tracks.flatMap((track) => known.get(track) ?? entryOf(track) ?? [])
  }

  /** The ids of the tracks some layers draw within reach of a point, each once. */
  const drawnAt = ({ x, y }: { x: number; y: number }, layers: string[]): string[] => {
    if (!map.getSource(TRACKS)) {
      return []
    }
    const reach: [PointLike, PointLike] = [
      [x - SELECT_TOLERANCE_PX, y - SELECT_TOLERANCE_PX],
      [x + SELECT_TOLERANCE_PX, y + SELECT_TOLERANCE_PX],
    ]
    const ids = map.queryRenderedFeatures(reach, { layers }).map(({ properties }) => properties.id)
    return [...new Set<string>(ids)]
  }

  map.on('click', ({ point }) => {
    current.onSelect(drawnAt(point, [TRACKS, DOTS]))
    const [dotId] = drawnAt(point, [DOTS])
    const dot = dots.find(({ track }) => track.id === dotId)
    if (dot) {
      map.fitBounds(dot.bounds, { padding: FIT_PADDING, maxZoom: FIT_MAX_ZOOM, linear: true })
    }
  })
  /** Emphasises the tracks under the pointer. */
  const hover = (ids: string[]): void => {
    if (ids.join() !== hovered.join()) {
      hovered = ids
      map.getCanvas().style.cursor = ids.length > 0 ? 'pointer' : ''
      emphasise()
    }
  }
  map.on('mousemove', ({ point }) => hover(drawnAt(point, [TRACKS, DOTS])))
  map.on('mouseout', () => hover([]))

  // The canvas takes the keyboard focus, so it carries the name and the hint of the element it fills. MapLibre moves the
  // map with the arrow keys and zooms it with + and -, and Enter on the map lists the tracks at its centre.
  const canvas = map.getCanvas()
  for (const name of ['role', 'aria-label', 'aria-describedby']) {
    const value = target.getAttribute(name)
    if (value) {
      canvas.setAttribute(name, value)
    }
  }
  canvas.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') {
      return
    }
    event.preventDefault()
    const centre = map.project(map.getCenter())
    const counted = bubbles
      .filter(({ marker }) => {
        const at = map.project(marker.getLngLat())
        const radius = marker.getElement().offsetWidth / 2
        return Math.hypot(at.x - centre.x, at.y - centre.y) <= radius
      })
      .flatMap(({ members }) => members.map((member) => member.track.id))
    current.onSelect([...drawnAt(centre, [TRACKS, DOTS]), ...counted])
  })

  setTracks(options.tracks)
  fit(false)
  layout()
  map.on('zoomend', layout)

  return {
    update(next: MapOverviewOptions): void {
      const tracksChanged = next.tracks !== current.tracks
      const dotsChanged = next.dots !== current.dots
      current = next
      if (tracksChanged) {
        setTracks(next.tracks)
        const view = map.getBounds()
        if (shown.length > 0 && !shown.some((entry) => view.intersects(entry.bounds))) {
          fit(false)
        }
      }
      if (tracksChanged || dotsChanged) {
        layout()
      } else {
        restyle()
      }
    },
    recenter: () => fit(true),
    destroy(): void {
      map.remove()
    },
  }
}
