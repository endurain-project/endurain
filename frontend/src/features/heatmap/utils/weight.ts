/**
 * Maps heatmap cell counts to the 0..1 intensities the map draws. The scale is
 * logarithmic, so one street ridden every day does not wash out the places
 * visited a handful of times.
 */

import type { HeatPoint } from '@/composables/useMapProvider'
import type { HeatmapCell } from '@/features/heatmap/types'

/**
 * Converts cells to weighted map points.
 *
 * @param cells - The cells of the grid.
 * @param maxCount - The largest count among them.
 * @returns One point per cell, its weight `log(1 + count) / log(1 + maxCount)`; empty when `maxCount` is 0.
 */
export function toHeatPoints(cells: readonly HeatmapCell[], maxCount: number): HeatPoint[] {
  if (maxCount <= 0) {
    return []
  }
  const scale = Math.log1p(maxCount)
  return cells.map((cell) => ({
    lat: cell.lat,
    lng: cell.lng,
    weight: Math.log1p(cell.count) / scale,
  }))
}
