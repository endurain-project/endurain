/**
 * Maps heatmap cell counts to the 0..1 intensities the map draws. The scale is
 * logarithmic, so one street ridden every day does not wash out the places
 * visited a handful of times, and starts where a place visited once can be seen
 * over the map.
 */

import type { HeatPoint } from '@/composables/useMapProvider'
import type { HeatmapCell } from '@/features/heatmap/types'

/** Weight of a place visited once among places visited far more often. */
const MIN_WEIGHT = 0.25

/**
 * Converts cells to weighted map points.
 *
 * @param cells - The cells of the grid.
 * @param maxCount - The largest count among them.
 * @returns One point per cell, weighted from {@link MIN_WEIGHT} to 1 by
 *   `log(count) / log(maxCount)`, or 1 when every count is 1; empty when `maxCount` is 0.
 */
export function toHeatPoints(cells: readonly HeatmapCell[], maxCount: number): HeatPoint[] {
  if (maxCount <= 0) {
    return []
  }
  const scale = Math.log(maxCount)
  return cells.map((cell) => ({
    lat: cell.lat,
    lng: cell.lng,
    weight: scale === 0 ? 1 : MIN_WEIGHT + (1 - MIN_WEIGHT) * (Math.log(cell.count) / scale),
  }))
}
