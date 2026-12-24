import type {
  ThresholdMetric,
  TrainingSport,
  ZoneMethod,
  ZonePreset,
} from '@/features/training/types'

import {
  ANCHORS_BY_METHOD,
  DESCENDING_METHODS,
  EDGE_BOUNDS,
  ZONE_PRESETS,
} from '@/features/training/constants'

/**
 * Why a list of edges cannot be saved: `whole` is a typed edge that is not a whole number,
 * `incomplete` a blank or malformed one.
 */
export type EdgesIssue = 'whole' | 'incomplete' | 'bounds' | 'increasing' | 'decreasing'

/**
 * The presets of a method, the one preferred for the sport first.
 *
 * @param method - How the edges are read.
 * @param sport - The sport the set is for, `null` for all sports.
 * @returns The method's presets, empty when it has none.
 */
export function presetsFor(method: ZoneMethod, sport: TrainingSport | null): ZonePreset[] {
  const offered = ZONE_PRESETS.filter((preset) => preset.method === method)
  return [
    ...offered.filter((preset) => preset.preferredFor.includes(sport)),
    ...offered.filter((preset) => !preset.preferredFor.includes(sport)),
  ]
}

/**
 * The preset a method and edges are exactly.
 *
 * @param method - How the edges are read.
 * @param edges - The edges, in whole percent, in order.
 * @returns The matching preset, or `null` for custom edges.
 */
export function matchPreset(method: ZoneMethod, edges: readonly number[]): ZonePreset | null {
  return (
    ZONE_PRESETS.find(
      (preset) =>
        preset.method === method &&
        preset.edges.length === edges.length &&
        preset.edges.every((edge, index) => edge === edges[index]),
    ) ?? null
  )
}

/**
 * What a zone is called under a preset's model.
 *
 * @param preset - The preset the zones are, `null` for custom edges.
 * @param zone - The zone number, from 1.
 * @returns The label the `training.zones.zone` text takes, and the key of the zone's name when the
 *   model names its zones.
 */
export function zoneLabel(
  preset: ZonePreset | null,
  zone: number,
): { label: string; nameKey: string | null } {
  return {
    label: preset?.zoneLabels?.[zone - 1] ?? String(zone),
    nameKey: preset?.hasZoneNames ? `training.zones.zoneName.${preset.id}.${zone}` : null,
  }
}

/**
 * The typed edges as whole numbers, when every one of them is.
 *
 * @param edges - The typed edges, `null` for a blank or malformed one.
 * @returns The edges, or `null` when one is blank or not a whole number.
 */
export function wholeEdges(edges: readonly (number | null)[]): number[] | null {
  const whole: number[] = []
  for (const edge of edges) {
    if (edge === null || !Number.isInteger(edge)) {
      return null
    }
    whole.push(edge)
  }
  return whole
}

/**
 * Applies the rules the backend applies to a set's edges, except their count, which the form keeps
 * within bounds by what it offers.
 *
 * @param method - How the edges are read.
 * @param edges - The typed edges, `null` for a blank or malformed one.
 * @returns The first problem found, or `null` when the edges can be saved.
 */
export function checkEdges(
  method: ZoneMethod,
  edges: readonly (number | null)[],
): EdgesIssue | null {
  if (edges.some((edge) => edge !== null && !Number.isInteger(edge))) {
    return 'whole'
  }
  const whole = wholeEdges(edges)
  if (whole === null) {
    return 'incomplete'
  }
  const [lowest, highest] = EDGE_BOUNDS[method]
  if (whole.some((edge) => edge < lowest || edge > highest)) {
    return 'bounds'
  }
  const descending = DESCENDING_METHODS.includes(method)
  // Each edge after the first against the one before it (`whole[index]`, as the slice starts at 1).
  const ordered = whole.slice(1).every((edge, index) => {
    const before = whole[index]
    return before !== undefined && (descending ? edge < before : edge > before)
  })
  if (ordered) {
    return null
  }
  return descending ? 'decreasing' : 'increasing'
}

/**
 * Turns percentage edges into bpm, watts or metres per second. Mirrors the backend `absolute_edges`
 * (`training_zones/edges.py`): the edges always ascend, since a pace method's percentages descend
 * and so their speeds ascend, and each product is taken before the division by 100.
 *
 * @param method - How the edges are read.
 * @param edgesPercent - The edges, in whole percent of the method's anchor.
 * @param anchors - The threshold values in force, by metric; a metric with no value is `null` or absent.
 * @returns The edges, ascending, or `null` when an anchor the method needs is unknown or the
 *   heart-rate reserve is not positive.
 */
export function absoluteEdges(
  method: ZoneMethod,
  edgesPercent: readonly number[],
  anchors: Partial<Record<ThresholdMetric, number | null>>,
): number[] | null {
  const [first, second] = ANCHORS_BY_METHOD[method].map((metric) => anchors[metric] ?? null)
  if (first === null || first === undefined) {
    return null
  }
  if (method === 'percent_hrr') {
    // The reserve reads the max heart rate first and the resting heart rate second.
    if (second === null || second === undefined || first <= second) {
      return null
    }
    return edgesPercent.map((edge) => second + ((first - second) * edge) / 100)
  }
  if (method === 'percent_threshold_pace') {
    return edgesPercent.map((edge) => 100_000 / (first * edge))
  }
  if (method === 'percent_css') {
    return edgesPercent.map((edge) => 10_000 / (first * edge))
  }
  return edgesPercent.map((edge) => (first * edge) / 100)
}
