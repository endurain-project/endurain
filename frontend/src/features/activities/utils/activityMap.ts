import type { GeoPoint, MapTrack } from '@/composables/useMapProvider'
import type { ActivityBadgeType } from '@/components/ui/activity-type-badge'
import type { ActivityType } from '../types'

import { activityBadgeCategory } from './activityType'

/** One leg's route, for drawing a multisport activity. */
export interface LegRoute {
  /** The leg's id. */
  id: string
  /** The leg's sport, which colours its line. */
  activityType: ActivityType
  /** The leg's track points, in order; empty for a leg without GPS. */
  points: GeoPoint[]
}

/** The track colour of each activity category, as `activityTrackColors()` returns it. */
export type TrackColors = Record<ActivityBadgeType, string>

/**
 * The map of one activity that is not a multisport activity: one line in its sport's colour, marked at its ends.
 *
 * @param activityType - The activity's sport.
 * @param points - The activity's track points, in order.
 * @param colors - The track colour of each activity category.
 * @returns The track, or `null` when there are no points to draw.
 */
export function singleRouteTrack(
  activityType: ActivityType,
  points: GeoPoint[],
  colors: TrackColors,
): MapTrack | null {
  const start = points[0]
  const finish = points[points.length - 1]
  if (!start || !finish) {
    return null
  }
  return { lines: [{ points, color: colors[activityBadgeCategory(activityType)] }], start, finish }
}

/**
 * The map of a multisport activity: one line per leg in the leg's sport colour. With `activeLegId` (a leg's own
 * page) the other legs are muted and the markers are the active leg's ends; without it (the multisport activity's
 * page) no leg is muted and the markers are the first and last points of the race.
 *
 * @param legs - The legs, in leg order.
 * @param activeLegId - The leg whose page shows the map, or `null` on the multisport activity's page.
 * @param colors - The track colour of each activity category.
 * @returns The track, or `null` when no leg has points, or when `activeLegId` names a leg without points.
 */
export function legsRouteTrack(
  legs: LegRoute[],
  activeLegId: string | null,
  colors: TrackColors,
): MapTrack | null {
  const drawn = legs.filter((leg) => leg.points.length > 0)
  // The markers sit at the ends of the race, or of the active leg on its own page.
  const marked = activeLegId === null ? drawn : drawn.filter((leg) => leg.id === activeLegId)
  const lastPoints = marked[marked.length - 1]?.points ?? []
  const start = marked[0]?.points[0]
  const finish = lastPoints[lastPoints.length - 1]
  if (!start || !finish) {
    return null
  }
  return {
    lines: drawn.map((leg) => ({
      points: leg.points,
      color: colors[activityBadgeCategory(leg.activityType)],
      muted: activeLegId !== null && leg.id !== activeLegId,
    })),
    start,
    finish,
  }
}
