import type { Schemas } from '@/types'

import { activityUuid } from './activity'

/**
 * Builds a best effort as a read across a user's activities answers it: a 5 km run of 20 minutes.
 *
 * @param overrides - Fields to override.
 * @returns The wire shape of the effort.
 */
export function makeBestEffortDto(
  overrides: Partial<Schemas['BestEffortRead']> = {},
): Schemas['BestEffortRead'] {
  return {
    record_type: 'run_5k',
    activity_id: activityUuid(1),
    activity_start_at: '2026-03-05T12:00:00Z',
    timezone: 'UTC',
    elapsed_seconds: 1200,
    distance_meters: 5000,
    average_power_watts: null,
    duration_seconds: null,
    elevation_gain_meters: null,
    ...overrides,
  }
}

/**
 * Builds a best effort on the page of the activity that holds it.
 *
 * @param overrides - Fields to override.
 * @returns The wire shape of the row.
 */
export function makeActivityBestEffortDto(
  overrides: Partial<Schemas['ActivityBestEffortRead']> = {},
): Schemas['ActivityBestEffortRead'] {
  return {
    ...makeBestEffortDto(),
    start_offset_seconds: 65,
    end_offset_seconds: 1265,
    rank_when_set: null,
    ...overrides,
  }
}
