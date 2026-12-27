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

/**
 * Builds a place an activity read embeds: a personal record of 20 minutes over 5 km.
 *
 * @param overrides - Fields to override.
 * @returns The wire shape of the place.
 */
export function makeActivityRecordDto(
  overrides: Partial<Schemas['ActivityRecordEmbedded']> = {},
): Schemas['ActivityRecordEmbedded'] {
  return {
    record_type: 'run_5k',
    activity_id: activityUuid(1),
    elapsed_seconds: 1200,
    distance_meters: 5000,
    average_power_watts: null,
    duration_seconds: null,
    elevation_gain_meters: null,
    rank_when_set: 1,
    ...overrides,
  }
}
