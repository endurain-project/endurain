import type { UnitKey } from '@/i18n'

import type { ActivityType } from '@/features/activities/types'
import type { TrainingSport, ZoneKind } from '@/features/training/types'

import { paceUnitLabel, type Units } from '@/features/activities/utils/format'
import { formatPaceRange, formatWholeRange } from '@/features/activities/utils/zones'

/** The bounds of one zone: `null` below zone 1 and above the last zone. */
export interface ZoneBound {
  /** Zone number, 1 for the easiest zone. */
  zone: number
  /** Lower bound, inclusive; `null` for zone 1. */
  low: number | null
  /** Upper bound, exclusive; `null` for the last zone. */
  high: number | null
}

/**
 * Picks the activity type whose pace unit a sport is shown in. Swimming is paced per 100 m or
 * 100 yd, rowing and stand-up paddling per 500 m and every other sport per km or mile, which is
 * how the thresholds on the same page show them.
 *
 * @param sport - The sport the zones are for, `null` for all sports.
 * @returns The activity type to format paces with.
 */
export function paceActivityType(sport: TrainingSport | null): ActivityType {
  if (sport === 'swim') {
    return 'lap_swimming'
  }
  if (sport === 'rowing' || sport === 'stand_up_paddling') {
    return sport
  }
  return 'run'
}

/**
 * Builds the bounds of every zone from the edges between them: n edges make n + 1 zones.
 *
 * @param edges - The edges, ascending.
 * @returns One bound per zone, easiest first.
 */
export function zoneBounds(edges: readonly number[]): ZoneBound[] {
  return Array.from({ length: edges.length + 1 }, (_, index) => ({
    zone: index + 1,
    low: edges[index - 1] ?? null,
    high: edges[index] ?? null,
  }))
}

/**
 * Formats one zone's range in the viewer's units.
 *
 * @param kind - What the zones divide.
 * @param bound - The zone's bounds, in bpm, watts or metres per second.
 * @param sport - The sport the zones are for, `null` for all sports; picks the pace unit.
 * @param units - The user's unit system.
 * @returns The label, without a unit: the card shows it once.
 */
export function formatZoneRange(
  kind: ZoneKind,
  bound: Pick<ZoneBound, 'low' | 'high'>,
  sport: TrainingSport | null,
  units: Units,
): string {
  return kind === 'pace'
    ? formatPaceRange(bound, paceActivityType(sport), units)
    : formatWholeRange(bound)
}

/**
 * Resolves the unit the ranges of a kind are in.
 *
 * @param kind - What the zones divide.
 * @param sport - The sport the zones are for, `null` for all sports.
 * @param units - The user's unit system.
 * @returns The unit key under `units.`.
 */
export function zoneUnit(kind: ZoneKind, sport: TrainingSport | null, units: Units): UnitKey {
  if (kind === 'pace') {
    return paceUnitLabel(paceActivityType(sport), units)
  }
  return kind === 'power' ? 'w' : 'bpm'
}
