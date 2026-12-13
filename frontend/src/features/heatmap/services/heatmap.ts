/**
 * Heatmap service — the DTO ↔ domain boundary for the `/heatmap` view.
 *
 * `GET /activities/heatmap` aggregates the caller's own routes into the cells
 * of one map area. The DTO is the generated `HeatmapRead` schema and never
 * leaves this module.
 */

import { apiFetch } from '@/services/http'
import type { Schemas } from '@/types'

import type { HeatmapArea, HeatmapData, HeatmapFilters } from '@/features/heatmap/types'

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
 * @param filters - The type and date filters; an absent one is left out.
 * @returns The query string, without the leading `?`.
 */
export function heatmapSearch(area: HeatmapArea, filters: HeatmapFilters): string {
  const search = new URLSearchParams({
    zoom: String(area.zoom),
    west: String(area.west),
    south: String(area.south),
    east: String(area.east),
    north: String(area.north),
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
 * Fetches the caller's route heatmap for an area.
 *
 * @param area - The area to aggregate.
 * @param filters - The type and date filters.
 * @param signal - Optional abort signal for cancellation.
 * @returns The cells of the area and the extent of every matching route.
 * @throws {HttpError} When the request fails.
 */
export async function fetchHeatmap(
  area: HeatmapArea,
  filters: HeatmapFilters,
  signal?: AbortSignal,
): Promise<HeatmapData> {
  const dto = await apiFetch<HeatmapReadDto>(
    `/activities/heatmap?${heatmapSearch(area, filters)}`,
    {
      signal,
    },
  )
  return mapHeatmap(dto)
}
