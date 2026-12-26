/**
 * Heatmap service — the DTO ↔ domain boundary for the `/heatmap` view.
 *
 * `GET /activities/heatmap` aggregates the routes the caller may see into the
 * cells of one map area. The DTO is the generated `HeatmapRead` schema and never
 * leaves this module.
 */

import { apiFetch } from '@/services/http'
import type { Schemas } from '@/types'

import type { HeatmapArea, HeatmapData, HeatmapFilters } from '@/features/heatmap/types'
import { splitAtDateLine } from '@/features/heatmap/utils/area'

/** The heatmap response as the backend sends it. */
type HeatmapReadDto = Schemas['HeatmapRead']

/**
 * Maps a heatmap response to the domain model.
 *
 * @param dto - The raw backend response.
 * @returns The cells, their size, the largest count and the bounds as `[[south, west], [north, east]]`.
 */
export function mapHeatmap(dto: HeatmapReadDto): HeatmapData {
  return {
    cells: dto.cells.map((cell) => ({
      lat: cell.latitude,
      lng: cell.longitude,
      count: cell.count,
    })),
    cellSizePx: dto.cell_size_px,
    maxCount: dto.max_count,
    bounds: dto.bounds
      ? [
          [dto.bounds.south, dto.bounds.west],
          [dto.bounds.north, dto.bounds.east],
        ]
      : null,
  }
}

/**
 * Builds the query string of a heatmap request.
 *
 * @param area - The area to aggregate.
 * @param filters - The scope, and the type and date filters; an absent one is left out.
 * @returns The query string, without the leading `?`.
 */
export function heatmapSearch(area: HeatmapArea, filters: HeatmapFilters): string {
  const search = new URLSearchParams({
    zoom: String(area.zoom),
    west: String(area.west),
    south: String(area.south),
    east: String(area.east),
    north: String(area.north),
    scope: filters.scope,
  })
  if (filters.type) {
    search.set('type', filters.type)
  }
  if (filters.startDate) {
    search.set('start_date', filters.startDate)
  }
  if (filters.endDate) {
    search.set('end_date', filters.endDate)
  }
  return search.toString()
}

/**
 * Fetches the route heatmap of an area.
 *
 * An area across the date line, or onto a copy of the world beside the main
 * one, is read one side at a time, and each side's cells are moved to the copy
 * where the map shows them.
 *
 * @param area - The area to aggregate; its longitudes may pass -180 or 180.
 * @param filters - The scope, type and date filters.
 * @param signal - Optional abort signal for cancellation.
 * @returns The cells of the area and the extent of every matching route.
 * @throws {HttpError} When a request fails.
 */
export async function fetchHeatmap(
  area: HeatmapArea,
  filters: HeatmapFilters,
  signal?: AbortSignal,
): Promise<HeatmapData> {
  const answers = await Promise.all(
    splitAtDateLine(area).map(async (part) => {
      const heatmap = mapHeatmap(
        await apiFetch<HeatmapReadDto>(`/activities/heatmap?${heatmapSearch(part.area, filters)}`, {
          signal,
        }),
      )
      const cells = part.shifts.flatMap((shift) =>
        heatmap.cells.map((cell) => ({ ...cell, lng: cell.lng + shift })),
      )
      return { ...heatmap, cells }
    }),
  )
  // The parts share the zoom and filters, so the cell size and the extent of every matching route too.
  return answers.reduce((merged, next) => ({
    ...merged,
    cells: merged.cells.concat(next.cells),
    maxCount: Math.max(merged.maxCount, next.maxCount),
  }))
}
