import type {
  ActivityBestEffort,
  ActivityBestEffortDto,
  ActivityRecord,
  BestEffort,
  BestEffortDto,
  BestEffortHistorySlice,
  RecordEffort,
  RecordEffortDto,
  RecordSport,
  RecordType,
  UserRecord,
} from '../types'
import type { Schemas } from '@/types'

import { apiFetch } from '@/services/http'
import { fetchAllPages } from '@/services/pagination'

/** Maps what an effort measured, which every read of one carries. */
function mapRecordEffort(dto: RecordEffortDto): RecordEffort {
  return {
    recordType: dto.record_type,
    activityId: dto.activity_id,
    elapsedSeconds: dto.elapsed_seconds ?? null,
    distanceMeters: dto.distance_meters ?? null,
    averagePowerWatts: dto.average_power_watts ?? null,
    elevationGainMeters: dto.elevation_gain_meters ?? null,
  }
}

/**
 * Maps a place an activity read embeds to the domain model.
 *
 * @param dto - The wire payload.
 * @returns The place.
 */
export function mapActivityRecord(dto: Schemas['ActivityRecordEmbedded']): ActivityRecord {
  return {
    ...mapRecordEffort(dto),
    rankWhenSet: dto.rank_when_set,
    startOffsetSeconds: dto.start_offset_seconds ?? null,
    endOffsetSeconds: dto.end_offset_seconds ?? null,
    thumbnailPosition: dto.thumbnail_position ?? null,
  }
}

/**
 * Maps a best-effort DTO to the domain model.
 *
 * @param dto - The wire payload.
 * @returns The best effort.
 */
export function mapBestEffort(dto: BestEffortDto): BestEffort {
  return {
    ...mapRecordEffort(dto),
    activityStartAt: dto.activity_start_at,
    timezone: dto.timezone,
  }
}

/**
 * Maps a row of an activity's best efforts to the domain model.
 *
 * @param dto - The wire payload.
 * @returns The best effort, with where it lies in the activity and the place it took.
 */
export function mapActivityBestEffort(dto: ActivityBestEffortDto): ActivityBestEffort {
  return {
    ...mapBestEffort(dto),
    startOffsetSeconds: dto.start_offset_seconds ?? null,
    endOffsetSeconds: dto.end_offset_seconds ?? null,
    rankWhenSet: dto.rank_when_set ?? null,
  }
}

/**
 * Fetches every best effort of an activity. There is no public endpoint.
 *
 * @param id - Activity identifier.
 * @param signal - Optional abort signal for cancellation.
 * @returns The rows, in catalogue order.
 */
export async function fetchActivityBestEfforts(
  id: string,
  signal?: AbortSignal,
): Promise<ActivityBestEffort[]> {
  const dtos = await fetchAllPages<ActivityBestEffortDto>(
    `/activities/${id}/best-efforts`,
    undefined,
    { signal },
  )
  return dtos.map(mapActivityBestEffort)
}

/**
 * Fetches a user's records for one sport.
 *
 * @param userId - The user whose records they are.
 * @param sport - The sport.
 * @param signal - Optional abort signal for cancellation.
 * @returns Every record of the sport in catalogue order, each with at most three efforts.
 */
export async function fetchUserRecords(
  userId: string,
  sport: RecordSport,
  signal?: AbortSignal,
): Promise<UserRecord[]> {
  const dto = await apiFetch<Schemas['UserRecordsRead']>(
    `/users/${userId}/records?sport=${sport}`,
    { signal },
  )
  return dto.records.map((record) => ({
    recordType: record.record_type,
    efforts: record.efforts.map(mapBestEffort),
  }))
}

/**
 * Fetches one slice of a user's efforts for one record.
 *
 * @param userId - The user whose efforts they are.
 * @param recordType - The record.
 * @param cursor - Cursor from the previous slice, or `null` for the newest efforts.
 * @param signal - Optional abort signal for cancellation.
 * @returns The slice, the cursor of the next one and the owner's detail limit.
 */
export async function fetchBestEffortHistory(
  userId: string,
  recordType: RecordType,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<BestEffortHistorySlice> {
  const params = new URLSearchParams({ record_type: recordType })
  if (cursor !== null) {
    params.set('cursor', cursor)
  }
  const dto = await apiFetch<Schemas['BestEffortHistoryPage']>(
    `/users/${userId}/best-efforts?${params.toString()}`,
    { signal },
  )
  return {
    items: dto.items.map(mapBestEffort),
    nextCursor: dto.next_cursor ?? null,
    detailDays: dto.detail_days,
  }
}
