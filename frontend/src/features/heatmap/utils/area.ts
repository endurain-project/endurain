/**
 * Pure Web Mercator maths deciding which area the heatmap fetches for a map
 * viewport. The area is the viewport padded by half its size on every side and
 * snapped outward to the 256-pixel tiles of its zoom, so small pans stay inside
 * the area already fetched and nearby viewports share one cache key. It stays
 * inside the size the backend accepts.
 *
 * Longitudes are not wrapped: an area can cross the date line or reach onto the
 * copies of the world the map shows beside the main one. The backend reads one
 * side of the date line at a time, so such an area is read in parts
 * ({@link splitAtDateLine}).
 */

import type { MapViewport } from '@/composables/useMapProvider'
import type { HeatmapArea } from '@/features/heatmap/types'

/** Side of a map tile, in pixels. */
const TILE_PX = 256
/** Highest zoom the backend accepts. */
export const MAX_ZOOM = 19
/** Web Mercator latitude limit, in degrees: the latitude {@link yToLat} gives the edge of the map. */
const MAX_LATITUDE = (Math.atan(Math.sinh(Math.PI)) * 180) / Math.PI
/**
 * Widest and tallest area fetched, in pixels at its zoom: the backend accepts
 * 8192, and a pixel's rounding on its side is kept clear of that limit.
 */
const MAX_AREA_PX = 8192 - 2 * TILE_PX

/** Width of the world at a zoom, in pixels. */
function worldPx(zoom: number): number {
  return TILE_PX * 2 ** zoom
}

/** Clamps a value into `[min, max]`. */
function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max)
}

/** Horizontal pixel of a longitude at a zoom. */
function lngToX(lng: number, zoom: number): number {
  return ((lng + 180) / 360) * worldPx(zoom)
}

/** Vertical pixel of a latitude at a zoom, growing southwards. */
function latToY(lat: number, zoom: number): number {
  const phi = (clamp(lat, -MAX_LATITUDE, MAX_LATITUDE) * Math.PI) / 180
  return ((1 - Math.asinh(Math.tan(phi)) / Math.PI) / 2) * worldPx(zoom)
}

/** Longitude of a horizontal pixel at a zoom. */
function xToLng(x: number, zoom: number): number {
  return (x / worldPx(zoom)) * 360 - 180
}

/** Latitude of a vertical pixel at a zoom. */
function yToLat(y: number, zoom: number): number {
  return (Math.atan(Math.sinh(Math.PI * (1 - (2 * y) / worldPx(zoom)))) * 180) / Math.PI
}

/**
 * Pads an interval by half its length on each side, snaps it outward to whole
 * tiles, keeps it inside `[min, max]` and no longer than {@link MAX_AREA_PX}.
 *
 * @param start - Start of the interval, in pixels.
 * @param end - End of the interval, in pixels.
 * @param min - Lowest pixel the interval may reach.
 * @param max - Highest pixel the interval may reach.
 * @returns The snapped `[start, end]`.
 */
function padAndSnap(start: number, end: number, min: number, max: number): [number, number] {
  const pad = Math.min((end - start) / 2, Math.max(0, (MAX_AREA_PX - (end - start)) / 2))
  let snappedStart = Math.max(min, Math.floor((start - pad) / TILE_PX) * TILE_PX)
  let snappedEnd = Math.min(max, Math.ceil((end + pad) / TILE_PX) * TILE_PX)
  while (snappedEnd - snappedStart > MAX_AREA_PX) {
    // Snapping outward added up to a tile on each side: give the excess back on the longer side.
    if (start - snappedStart > snappedEnd - end) {
      snappedStart += TILE_PX
    } else {
      snappedEnd -= TILE_PX
    }
  }
  return [snappedStart, snappedEnd]
}

/**
 * Decides the area to fetch for a viewport.
 *
 * @param viewport - The visible map viewport.
 * @returns The area, or null when the viewport has no width or height.
 */
export function toFetchArea(viewport: MapViewport): HeatmapArea | null {
  const zoom = clamp(Math.round(viewport.zoom), 0, MAX_ZOOM)
  if (viewport.east <= viewport.west || viewport.north <= viewport.south) {
    return null
  }
  const world = worldPx(zoom)
  const [left, right] = padAndSnap(
    lngToX(viewport.west, zoom),
    lngToX(viewport.east, zoom),
    -Infinity,
    Infinity,
  )
  const [top, bottom] = padAndSnap(
    latToY(viewport.north, zoom),
    latToY(viewport.south, zoom),
    0,
    world,
  )
  return {
    zoom,
    west: xToLng(left, zoom),
    south: yToLat(bottom, zoom),
    east: xToLng(right, zoom),
    north: yToLat(top, zoom),
  }
}

/**
 * Tells whether an area already fetched covers a viewport, so no new fetch is needed.
 *
 * @param area - The area fetched.
 * @param viewport - The visible map viewport.
 * @returns True when the viewport is at the area's zoom and inside it.
 */
export function covers(area: HeatmapArea, viewport: MapViewport): boolean {
  return (
    area.zoom === clamp(Math.round(viewport.zoom), 0, MAX_ZOOM) &&
    viewport.west >= area.west &&
    viewport.east <= area.east &&
    clamp(viewport.south, -MAX_LATITUDE, MAX_LATITUDE) >= area.south &&
    clamp(viewport.north, -MAX_LATITUDE, MAX_LATITUDE) <= area.north
  )
}

/** A part of an area the backend can read: a box on the main copy of the world, and where to draw it. */
export interface HeatmapAreaPart {
  /** The box, between -180 and 180 degrees of longitude. */
  area: HeatmapArea
  /** The degrees to add to the longitudes read, once for each copy of the world the area shows them on. */
  shifts: number[]
}

/**
 * Splits an area into the boxes the backend reads, one for each copy of the
 * world it reaches, or a single box of the whole world when it is wider than
 * the world.
 *
 * @param area - The area, with longitudes that may pass -180 or 180.
 * @returns The parts, from west to east.
 */
export function splitAtDateLine(area: HeatmapArea): HeatmapAreaPart[] {
  const shifts: number[] = []
  const lastCopy = Math.ceil((area.east + 180) / 360) - 1
  for (let copy = Math.floor((area.west + 180) / 360); copy <= lastCopy; copy++) {
    shifts.push(copy * 360)
  }
  if (area.east - area.west >= 360) {
    return [{ area: { ...area, west: -180, east: 180 }, shifts }]
  }
  return shifts.map((shift) => ({
    area: {
      ...area,
      west: Math.max(area.west, shift - 180) - shift,
      east: Math.min(area.east, shift + 180) - shift,
    },
    shifts: [shift],
  }))
}
