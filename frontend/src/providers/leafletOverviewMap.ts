/**
 * The Leaflet provider's overview map: many tracks on one canvas. A track may have several lines in their own colours,
 * one per leg of a multisport activity, and is drawn, picked and counted as one. Unless dots are turned off, a track
 * too small to read at the current zoom is drawn as a dot instead of its lines, and nearby dots merge into a bubble
 * counting their tracks, so a lone activity far from the others stays visible when the map is zoomed out.
 *
 * The pure {@link idsNear} and {@link clusterPoints} helpers are exported so hit-testing and grouping can be
 * unit-tested without a real map.
 */
import {
  canvas,
  circleMarker,
  divIcon,
  latLngBounds,
  layerGroup,
  LineUtil,
  map as createMap,
  marker,
  point,
  polyline,
  type CircleMarker,
  type LatLng,
  type LatLngBounds,
  type Map as LeafletMap,
  type Point,
  type Polyline,
} from 'leaflet'

import type {
  GeoPoint,
  MapOverviewInstance,
  MapOverviewOptions,
  MapOverviewTrack,
} from '@/composables/useMapProvider'

import { themeColor } from '@/lib/themeColor'
import { formatNumber } from '@/utils/formatNumber'

/** How close to a track, in screen pixels, a click selects it. */
const SELECT_TOLERANCE_PX = 8
/** The on-screen extent, in pixels, from which a track is drawn as a line rather than a dot. */
const READABLE_TRACK_PX = 24
/** How close together, in pixels, dots are merged into one bubble. */
const CLUSTER_RADIUS_PX = 40
/** The deepest zoom a fit to tracks goes to, so a short track is not shown at street level. */
const FIT_MAX_ZOOM = 15
/** The margin kept around fitted tracks, in pixels. */
const FIT_PADDING = point(32, 32)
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
/** Bubble diameters, in pixels, for fewer than 10, fewer than 100, and more tracks. */
const BUBBLE_SIZES = [28, 34, 40] as const
/** The bubble's look; `display` is left to Leaflet's marker styles, so the label centres itself. */
const BUBBLE_CLASS =
  'rounded-full border-2 border-card bg-primary font-sans text-meta font-medium text-primary-foreground tabular-nums outline-none focus-visible:ring-3 focus-visible:ring-ring/50'

/**
 * Finds the lines that pass within a distance of a point, all of them rather than the topmost only, so a click
 * where tracks overlap can offer every one.
 *
 * @param at - The clicked point, in pixels.
 * @param lines - Each line's id and its points, in the same pixels.
 * @param tolerance - The largest distance that counts as a hit, in pixels.
 * @returns The ids of the lines within `tolerance`, in input order.
 */
export function idsNear(
  at: Point,
  lines: ReadonlyArray<{ id: string; points: readonly Point[] }>,
  tolerance: number,
): string[] {
  return lines
    .filter(({ points }) =>
      points.some((current, index) => {
        const previous = points[index - 1]
        return previous
          ? LineUtil.pointToSegmentDistance(at, previous, current) <= tolerance
          : points.length === 1 && at.distanceTo(current) <= tolerance
      }),
    )
    .map(({ id }) => id)
}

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
 * @property lines - A polyline per line, built the first time the track is drawn.
 */
interface Entry {
  track: MapOverviewTrack
  points: GeoPoint[][]
  bounds: LatLngBounds
  lines: Polyline[] | null
}

/**
 * A bubble drawn on the map.
 *
 * @property at - Its centre.
 * @property radius - Its radius, in pixels.
 * @property members - The tracks it counts.
 */
interface Bubble {
  at: LatLng
  radius: number
  members: Entry[]
}

/**
 * Whether two tracks draw the same lines, the same points in the same colours, and the same dot.
 *
 * @param a - One track.
 * @param b - The other.
 * @returns `true` when the drawing of one serves the other.
 */
function drawsTheSame(a: MapOverviewTrack, b: MapOverviewTrack): boolean {
  return (
    a.color === b.color &&
    a.lines.length === b.lines.length &&
    a.lines.every(
      (line, index) =>
        line.points === b.lines[index]?.points && line.color === b.lines[index]?.color,
    )
  )
}

/**
 * Mounts an overview map of many tracks, fitted to them.
 *
 * @param target - The element to render into.
 * @param options - The tracks, the highlight and the callbacks.
 * @param addTiles - Adds the provider's tile layer to the map.
 * @returns The handle to update, recenter and destroy the map.
 */
export function mountLeafletOverview(
  target: HTMLElement,
  options: MapOverviewOptions,
  addTiles: (map: LeafletMap) => void,
): MapOverviewInstance {
  // Canvas draws thousands of polylines far faster than one SVG element each.
  const map = createMap(target, { attributionControl: true, preferCanvas: true })
  addTiles(map)
  // Leaflet's hover reach is half the line weight plus this tolerance, so hover and click agree.
  const renderer = canvas({ tolerance: SELECT_TOLERANCE_PX - OVERVIEW_WEIGHT / 2 })
  const markers = layerGroup().addTo(map)

  let current = options
  /** Every track seen so far, so a track that leaves the period and comes back keeps its polyline. */
  const entries = new Map<string, Entry>()
  /** The current tracks. */
  let shown: Entry[] = []
  /** The tracks drawn as lines at the current zoom. */
  let drawn = new Set<Entry>()
  /** The tracks drawn as dots at the current zoom. */
  let dots = new Map<Entry, CircleMarker>()
  /** The bubbles drawn at the current zoom. */
  let bubbles: Bubble[] = []

  const isHighlighted = (entry: Entry): boolean => current.highlighted.has(entry.track.id)
  const isDimmed = (entry: Entry): boolean => current.highlighted.size > 0 && !isHighlighted(entry)

  /** The resting style of a line, given the current highlight. */
  const lineStyleOf = (entry: Entry) => ({
    weight: isHighlighted(entry) ? HIGHLIGHT_WEIGHT : OVERVIEW_WEIGHT,
    opacity: isHighlighted(entry) ? 1 : isDimmed(entry) ? DIMMED_OPACITY : OVERVIEW_OPACITY,
  })

  /** The style of a dot, given the current highlight. */
  const dotStyleOf = (entry: Entry) => {
    const opacity = isDimmed(entry) ? DIMMED_OPACITY : 1
    return {
      radius: isHighlighted(entry) ? HIGHLIGHT_DOT_RADIUS : DOT_RADIUS,
      opacity,
      fillOpacity: opacity,
    }
  }

  /** The entry of a track, reused while it draws the same; `null` when its lines have no point. */
  const entryFor = (track: MapOverviewTrack): Entry | null => {
    const known = entries.get(track.id)
    if (known && drawsTheSame(known.track, track)) {
      return known
    }
    if (known?.lines && drawn.has(known)) {
      for (const line of known.lines) {
        map.removeLayer(line)
      }
      drawn.delete(known)
    }
    const points = continuousPoints(track)
    const all = points.flat()
    if (all.length === 0) {
      entries.delete(track.id)
      return null
    }
    const entry: Entry = { track, points, bounds: latLngBounds(all), lines: null }
    entries.set(track.id, entry)
    return entry
  }

  /** The polylines of a track, one per line, built on first use; hovering any of them emphasises them all. */
  const linesOf = (entry: Entry): Polyline[] => {
    if (!entry.lines) {
      const lines = entry.track.lines.map((line, index) =>
        polyline(entry.points[index] ?? [], { renderer, color: line.color, ...lineStyleOf(entry) }),
      )
      for (const line of lines) {
        line.on('mouseover', () => {
          for (const each of lines) {
            each.setStyle({ weight: HIGHLIGHT_WEIGHT, opacity: 1 })
          }
        })
        line.on('mouseout', () => {
          for (const each of lines) {
            each.setStyle(lineStyleOf(entry))
          }
        })
      }
      entry.lines = lines
    }
    return entry.lines
  }

  /** Fits the viewport to the current tracks, or shows the world when there are none. */
  const fit = (): void => {
    const bounds = latLngBounds([])
    for (const entry of shown) {
      bounds.extend(entry.bounds)
    }
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: FIT_PADDING, maxZoom: FIT_MAX_ZOOM })
    } else {
      map.setView([0, 0], 2)
    }
  }

  /** Zooms in on a group of tracks, or selects them when the map cannot zoom in any further. */
  const zoomTo = (members: readonly Entry[]): void => {
    const bounds = latLngBounds([])
    for (const member of members) {
      bounds.extend(member.bounds)
    }
    if (map.getBoundsZoom(bounds, false, FIT_PADDING) > map.getZoom()) {
      map.fitBounds(bounds, { padding: FIT_PADDING })
    } else {
      current.onSelect(members.map((member) => member.track.id))
    }
  }

  /** Applies the current highlight to the lines and dots whose style it changes. */
  const restyle = (): void => {
    for (const entry of drawn) {
      const style = lineStyleOf(entry)
      for (const line of linesOf(entry)) {
        if (line.options.weight !== style.weight || line.options.opacity !== style.opacity) {
          line.setStyle(style)
        }
      }
    }
    for (const [entry, dot] of dots) {
      dot.setStyle(dotStyleOf(entry))
    }
    for (const id of current.highlighted) {
      const entry = entries.get(id)
      if (entry && drawn.has(entry)) {
        for (const line of linesOf(entry)) {
          line.bringToFront()
        }
      }
    }
  }

  /**
   * Splits the current tracks into lines and dots for the current zoom, or draws them all as lines when dots are off,
   * and merges nearby dots into bubbles.
   */
  const layout = (): void => {
    const zoom = map.getZoom()
    const lines = new Set<Entry>()
    const small: Entry[] = []
    for (const entry of shown) {
      const southWest = map.project(entry.bounds.getSouthWest(), zoom)
      const northEast = map.project(entry.bounds.getNorthEast(), zoom)
      const extent = Math.max(northEast.x - southWest.x, southWest.y - northEast.y)
      if (!current.dots || extent >= READABLE_TRACK_PX) {
        lines.add(entry)
      } else {
        small.push(entry)
      }
    }
    for (const entry of drawn) {
      if (!lines.has(entry)) {
        for (const line of linesOf(entry)) {
          map.removeLayer(line)
        }
      }
    }
    for (const entry of lines) {
      if (!drawn.has(entry)) {
        for (const line of linesOf(entry)) {
          line.addTo(map)
        }
      }
    }
    drawn = lines

    markers.clearLayers()
    dots = new Map()
    bubbles = []
    // Read at each layout, so a dot's outline follows the theme the viewer switched to; it sets the dot off any tile.
    const outline = themeColor('--card')
    const centres = small.map((entry) => map.project(entry.bounds.getCenter(), zoom))
    for (const group of clusterPoints(centres, CLUSTER_RADIUS_PX)) {
      const members = group.flatMap((index) => small[index] ?? [])
      const [first] = members
      if (!first) {
        continue
      }
      if (members.length === 1) {
        const dot = circleMarker(first.bounds.getCenter(), {
          renderer,
          color: outline,
          weight: 2,
          fillColor: first.track.color,
          bubblingMouseEvents: false,
          ...dotStyleOf(first),
        })
        dot.on('click', () => {
          // Every track under the dot, as a click anywhere else on the map lists.
          current.onSelect(idsAt(first.bounds.getCenter()))
          map.fitBounds(first.bounds, { padding: FIT_PADDING, maxZoom: FIT_MAX_ZOOM })
        })
        dots.set(first, dot)
        markers.addLayer(dot)
        continue
      }
      let x = 0
      let y = 0
      for (const index of group) {
        x += centres[index]?.x ?? 0
        y += centres[index]?.y ?? 0
      }
      const count = members.length
      const size = BUBBLE_SIZES[count < 10 ? 0 : count < 100 ? 1 : 2]
      const label = document.createElement('span')
      label.className = 'flex size-full items-center justify-center'
      label.textContent = formatNumber(count)
      const at = map.unproject(point(x / count, y / count), zoom)
      bubbles.push({ at, radius: size / 2, members })
      const bubble = marker(at, {
        icon: divIcon({ html: label, className: BUBBLE_CLASS, iconSize: [size, size] }),
        keyboard: true,
        riseOnHover: true,
        title: current.clusterLabel(count),
      })
      bubble.on('click', () => zoomTo(members))
      markers.addLayer(bubble)
    }
    restyle()
  }

  /** Takes a new list of tracks, reusing the entries of the tracks already known. */
  const setTracks = (tracks: readonly MapOverviewTrack[]): void => {
    shown = tracks.flatMap((track) => entryFor(track) ?? [])
  }

  /** The ids of the tracks within reach of a point: the lines through it, the dots on it and those of a bubble on it. */
  const idsAt = (latlng: LatLng): string[] => {
    const zoom = map.getZoom()
    const at = map.project(latlng, zoom)
    const reach = latLngBounds(
      map.unproject(at.subtract([SELECT_TOLERANCE_PX, SELECT_TOLERANCE_PX]), zoom),
      map.unproject(at.add([SELECT_TOLERANCE_PX, SELECT_TOLERANCE_PX]), zoom),
    )
    // Only the tracks whose box the point reaches are measured, so a pick costs the points of the nearby tracks. Each
    // line is measured on its own, so no segment joins the end of one leg to the start of the next.
    const near = [...drawn, ...dots.keys()]
      .filter((entry) => entry.bounds.intersects(reach))
      .flatMap((entry) =>
        drawn.has(entry)
          ? entry.points.map((points) => ({
              id: entry.track.id,
              points: points.map((position) => map.project(position, zoom)),
            }))
          : [{ id: entry.track.id, points: [map.project(entry.bounds.getCenter(), zoom)] }],
      )
    const counted = bubbles
      .filter((bubble) => map.project(bubble.at, zoom).distanceTo(at) <= bubble.radius)
      .flatMap(({ members }) => members.map((member) => member.track.id))
    // A track whose lines pass the point more than once is listed once.
    return [...new Set([...idsNear(at, near, SELECT_TOLERANCE_PX), ...counted])]
  }

  map.on('click', (event) => current.onSelect(idsAt(event.latlng)))
  // From the keyboard, Leaflet moves the map with the arrow keys and zooms it with + and -, and Enter on the map lists
  // the tracks at its centre. Enter on a bubble is the bubble's own.
  map.on('keydown', ({ originalEvent }) => {
    if (originalEvent.key === 'Enter' && originalEvent.target === map.getContainer()) {
      originalEvent.preventDefault()
      current.onSelect(idsAt(map.getCenter()))
    }
  })

  setTracks(options.tracks)
  fit()
  layout()
  map.on('zoomend', layout)

  // Leaflet measures its container once; a layout change around the map would otherwise crop or offset it.
  const resizeObserver = new ResizeObserver(() => map.invalidateSize())
  resizeObserver.observe(target)

  return {
    update(next: MapOverviewOptions): void {
      const tracksChanged = next.tracks !== current.tracks
      const dotsChanged = next.dots !== current.dots
      current = next
      if (tracksChanged) {
        setTracks(next.tracks)
        const view = map.getBounds()
        if (shown.length > 0 && !shown.some((entry) => view.intersects(entry.bounds))) {
          fit()
        }
      }
      if (tracksChanged || dotsChanged) {
        layout()
      } else {
        restyle()
      }
    },
    recenter: fit,
    destroy(): void {
      resizeObserver.disconnect()
      map.remove()
    },
  }
}
