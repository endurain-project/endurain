import type { GeoPoint } from '@/composables/useMapProvider'
import type { ActivityMedia, ActivityStreams } from '@/features/activities/types'

import { positionAt } from '@/features/activities/utils/streams'

/** The samples of an activity and when they start. */
export interface TimedRoute {
  /** When the activity started (ISO 8601 instant), or `null` when it is hidden from the viewer. */
  startTime: string | null
  /** The activity's samples. */
  streams: ActivityStreams
}

/**
 * Where a photo belongs on the map: where its file says it was taken, or else where the activity
 * was when it was taken.
 *
 * @param photo - The photo.
 * @param routes - The routes on the map: the activity's own, or its legs'.
 * @returns The place, or `null` for a photo without one that was not taken during any of the routes.
 */
export function photoPoint(photo: ActivityMedia, routes: readonly TimedRoute[]): GeoPoint | null {
  if (photo.latitude !== null && photo.longitude !== null) {
    return { lat: photo.latitude, lng: photo.longitude }
  }
  if (photo.takenAt === null) {
    return null
  }
  const takenAt = Date.parse(photo.takenAt)
  for (const { startTime, streams } of routes) {
    const offset = startTime === null ? NaN : takenAt - Date.parse(startTime)
    if (offset >= 0 && offset <= (streams.offsetsMs[streams.offsetsMs.length - 1] ?? -1)) {
      return positionAt(streams, offset / 1000)
    }
  }
  return null
}
