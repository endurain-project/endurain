/**
 * Domain types of the route heatmap: the area fetched for the map, the filters,
 * and the grid of cells the backend aggregates routes into.
 */

import type { ActivityType } from '@/features/activities/types'
import type { Schemas } from '@/types'

/** Whose activities count: the user's own, or also those of others whose map the user may see. */
export type HeatmapScope = Schemas['HeatmapScope']

/** The box of a heatmap request, snapped to the map tiles of its zoom. */
export interface HeatmapArea {
  /** Integer zoom level the grid is built for. */
  zoom: number
  /** Western edge in decimal degrees. */
  west: number
  /** Southern edge in decimal degrees. */
  south: number
  /** Eastern edge in decimal degrees. */
  east: number
  /** Northern edge in decimal degrees. */
  north: number
}

/** The filters the user sets on the heatmap. */
export interface HeatmapFilters {
  /** Whose activities count. */
  scope: HeatmapScope
  /** Activity type to keep, or null for every type. */
  type: ActivityType | null
  /** First local date to include (`YYYY-MM-DD`), or null for no lower bound. */
  startDate: string | null
  /** Last local date to include (`YYYY-MM-DD`), or null for no upper bound. */
  endDate: string | null
}

/** One cell of the heatmap grid. */
export interface HeatmapCell {
  /** Latitude of the cell centre. */
  lat: number
  /** Longitude of the cell centre. */
  lng: number
  /** Number of activities that pass through the cell. */
  count: number
}

/** A heatmap answer: the cells of the fetched area and the extent of every matching route. */
export interface HeatmapData {
  /** The cells with at least one activity through them. */
  cells: HeatmapCell[]
  /** Side of a cell in screen pixels, at the zoom of the area. */
  cellSizePx: number
  /** The largest `count` among the cells; 0 when there are none. */
  maxCount: number
  /** `[[south, west], [north, east]]` of every matching route, or null when none has one. */
  bounds: [[number, number], [number, number]] | null
}
