import type { Schemas } from '@/types'
import type { PeriodRange } from '@/utils/datetime'

import { apiFetch } from '@/services/http'
import { isProblem } from '@/services/problems'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'
import { followJob, JobTimeoutError, type JobOf } from '@/services/jobStatus'
import { fetchAllPages, MAX_PAGE_SIZE } from '@/services/pagination'
import { mapEmbeddedUsers, mapPublicUser } from '@/features/users/services/publicUsers'
import { clientAppLabel } from '@/utils/clientApp'
import { pastWeekRange, todayIsoDate } from '@/utils/datetime'

import { isActivityType } from '../utils/activityType'
import { decodePolyline } from '../utils/polyline'
import { mapActivityOwner } from './activityOwner'
import { mapActivityMedia } from './activityMedia'
import { mapActivityBestEffort, mapActivityRecord } from './bestEfforts'

/** Job handle returned by the refresh endpoint; followed with `followJob`. */
type ActivityIngestionJob = Schemas['ActivityIngestionJobRead']

import type {
  ActivitiesPage,
  Activity,
  ActivityDetail,
  ActivityDto,
  ActivityEditDto,
  ActivityEditInput,
  ActivityExportFormat,
  ActivityFeedSlice,
  ActivityLap,
  ActivityLapDto,
  ActivityClimb,
  ActivityClimbDto,
  ActivityLength,
  ActivityLengthDto,
  ActivitySetDto,
  ManualActivityDto,
  ManualActivityInput,
  ActivityStats,
  ActivitySamplesDto,
  ActivityStreams,
  ActivitySocial,
  ActivitySummary,
  WeekActivitiesPage,
  ActivitySummaryDto,
  ActivityTrack,
  ActivityTrackDto,
  ActivityTrackPageDto,
  ActivityTrackSlice,
  ActivityType,
  ActivityUpload,
  ActivityWorkoutSet,
  ActivityWorkoutStep,
  ActivityWorkoutStepDto,
  ZoneBucket,
  TrimPreview,
  TrimWindow,
} from '../types'

/** Context controlling whether to hit the authenticated or public endpoints. */
export interface ActivityFetchContext {
  /** Whether the viewer is authenticated. */
  authenticated: boolean
  /** Optional abort signal (e.g. TanStack Query cancellation). */
  signal?: AbortSignal
}

/** How many equal-time buckets the server averages a longer activity's samples into. */
const STREAM_MAX_POINTS = 2000

/** Builds the authenticated or public path for an activity sub-resource. */
function resourcePath(authenticated: boolean, authedPath: string, publicPath: string): string {
  return authenticated ? authedPath : publicPath
}

/** Reads every row of an activity sub-collection on the authenticated or public endpoint. */
function fetchAllChildRows<T>(path: string, context: ActivityFetchContext): Promise<T[]> {
  return fetchAllPages<T>(path, undefined, { auth: context.authenticated, signal: context.signal })
}

/** One page of an activity child collection, as the API returns it. */
interface ChildPage<T> {
  items: T[] | null
  /** Next page number, or `null`/absent on the last page. */
  next?: number | null
}

/**
 * Maps the social summary an activity read may carry.
 *
 * @param dto - The social summary wire payload, or absent when the response carries none.
 * @returns The social summary model, or `null` when the response carries none.
 */
export function mapActivitySocial(
  dto: Schemas['ActivitySocialSummary'] | null | undefined,
): ActivitySocial | null {
  if (!dto) {
    return null
  }
  return {
    likeCount: dto.like_count,
    commentCount: dto.comment_count,
    viewerLikeId: dto.viewer_like_id ?? null,
    isLikeListVisible: dto.is_like_list_visible,
    recentLikers: (dto.recent_likers ?? []).map(mapPublicUser),
  }
}

/**
 * Maps an activity list item to the clean camelCase summary model, collapsing the nullable wire
 * fields into stable defaults.
 *
 * @param dto - The activity summary wire payload.
 * @returns The activity summary domain model.
 */
export function mapActivitySummary(dto: ActivitySummaryDto): ActivitySummary {
  return {
    id: dto.id,
    userId: dto.user_id ?? null,
    name: dto.name,
    description: dto.description ?? null,
    activityType: dto.activity_type,
    visibility: dto.visibility ?? 'public',
    isHidden: dto.is_hidden,
    gearIds: dto.gear_ids ?? [],
    parentActivityId: dto.parent_activity_id ?? null,
    version: rowVersion(dto.version),

    // The UTC instant plus the recording timezone. Views localize for display
    // via `useDateTimeFormat`, so the athlete's own wall clock is shown to
    // every viewer regardless of where they are.
    startTime: dto.start_time ?? null,
    timezone: dto.timezone ?? null,
    city: dto.city ?? null,
    town: dto.town ?? null,
    country: dto.country ?? null,

    distance: dto.distance,
    pace: dto.pace ?? null,
    averageSpeed: dto.average_speed ?? null,
    maxSpeed: dto.max_speed ?? null,
    averageHr: dto.average_hr ?? null,
    maxHr: dto.max_hr ?? null,
    averagePower: dto.average_power ?? null,
    maxPower: dto.max_power ?? null,
    normalizedPower: dto.normalized_power ?? null,
    averageCadence: dto.average_cad ?? null,
    maxCadence: dto.max_cad ?? null,
    elevationGain: dto.elevation_gain ?? null,
    elevationLoss: dto.elevation_loss ?? null,
    totalElapsedTime: dto.total_elapsed_time ?? null,
    totalTimerTime: dto.total_timer_time ?? null,
    calories: dto.calories ?? null,
    caloriesMethod: dto.calories_method ?? null,
    totalCycles: dto.total_cycles ?? null,
    poolLength: dto.pool_length ?? null,
    poolLengthUnit: dto.pool_length_unit ?? null,
    lengthCount: dto.length_count ?? null,
    swimStroke: dto.swim_stroke ?? null,

    stravaActivityId: dto.strava_activity_id ?? null,
    garminActivityId: dto.garminconnect_activity_id ?? null,

    workoutRpe: dto.workout_rpe ?? null,
    workoutFeeling: dto.workout_feeling ?? null,

    mapThumbnailUrl: dto.map_thumbnail_url ?? null,
    media: (dto.media ?? []).map(mapActivityMedia),
    social: mapActivitySocial(dto.social),
    personalRecords: (dto.records ?? []).map(mapActivityRecord),
    completedGoals: (dto.completed_goals ?? []).map((goal) => ({
      interval: goal.interval,
      activityType: goal.activity_type,
      metric: goal.goal_type,
    })),
    trimStartMs: dto.trim_start_ms ?? null,
    trimEndMs: dto.trim_end_ms ?? null,

    privacy: {
      hideStartTime: dto.hide_start_time ?? false,
      hideLocation: dto.hide_location ?? false,
      hideMap: dto.hide_map ?? false,
      hideHr: dto.hide_hr ?? false,
      hidePower: dto.hide_power ?? false,
      hideCadence: dto.hide_cadence ?? false,
      hideElevation: dto.hide_elevation ?? false,
      hideSpeed: dto.hide_speed ?? false,
      hidePace: dto.hide_pace ?? false,
      hideLaps: dto.hide_laps ?? false,
      hideWorkoutSetsSteps: dto.hide_workout_sets_steps ?? false,
      hideGear: dto.hide_gear ?? false,
      hidePhotos: dto.hide_photos ?? false,
      hideCalories: dto.hide_calories ?? false,
    },
  }
}

/**
 * Reads the upload an activity's data comes from out of its sources.
 *
 * @param sources - The activity's sources, as the wire carries them.
 * @returns The upload, or `null` when the data was not uploaded.
 */
export function mapActivityUpload(
  sources: readonly Schemas['ActivitySourceRead'][],
): ActivityUpload | null {
  const primary = sources.find((source) => source.is_primary)
  if (primary?.channel !== 'upload') {
    return null
  }
  return {
    app: { appId: primary.app_id ?? null, appName: primary.app_name ?? null },
    origin: clientAppLabel({
      appId: primary.origin_app ?? null,
      appName: primary.origin_name ?? null,
    }),
  }
}

/**
 * Maps a full activity DTO to the clean camelCase domain model: the summary plus the private
 * notes and what its sources say.
 *
 * @param dto - The activity wire payload.
 * @returns The activity domain model.
 */
export function mapActivity(dto: ActivityDto): Activity {
  return {
    ...mapActivitySummary(dto),
    privateNotes: dto.private_notes ?? null,
    excludedFromThresholds: dto.excluded_from_thresholds ?? false,
    sourceKinds: (dto.sources ?? []).map((source) => source.kind),
    upload: mapActivityUpload(dto.sources ?? []),
  }
}

/**
 * Maps a zone breakdown to ordered zone buckets. Returns `null` when the activity has no
 * breakdown for the channel.
 *
 * @param breakdown - A samples `heart_rate_zones`, `power_zones` or `pace_zones` field.
 * @returns Ordered zone buckets, or `null`.
 */
function mapZones(breakdown: ActivitySamplesDto['heart_rate_zones']): ZoneBucket[] | null {
  if (!breakdown) {
    return null
  }
  return breakdown.zones.map((entry) => ({
    zone: entry.zone,
    percent: entry.percent,
    low: entry.low,
    high: entry.high,
    timeSeconds: entry.time_seconds,
  }))
}

/**
 * Maps the samples DTO to the domain model, renaming the channels and decoding the heart-rate,
 * power and pace zone breakdowns into {@link ZoneBucket}s.
 *
 * @param dto - The samples wire payload.
 * @returns The streams domain model.
 */
export function mapActivityStreams(dto: ActivitySamplesDto): ActivityStreams {
  return {
    offsetsMs: dto.offsets_ms,
    latitude: dto.latitude,
    longitude: dto.longitude,
    elevation: dto.elevation,
    heartRate: dto.heart_rate,
    power: dto.power,
    cadence: dto.cadence,
    speed: dto.speed,
    pace: dto.pace,
    temperature: dto.temperature,
    distance: dto.distance,
    hrZones: mapZones(dto.heart_rate_zones),
    powerZones: mapZones(dto.power_zones),
    paceZones: mapZones(dto.pace_zones),
    decouplingPercent: dto.decoupling_percent,
  }
}

/**
 * Maps a lap DTO to the domain model.
 *
 * @param dto - The lap wire payload.
 * @returns The lap domain model.
 */
export function mapActivityLap(dto: ActivityLapDto): ActivityLap {
  return {
    id: dto.id,
    totalDistance: dto.total_distance ?? null,
    totalElapsedTime: dto.total_elapsed_time ?? null,
    totalTimerTime: dto.total_timer_time ?? null,
    enhancedAvgPace: dto.enhanced_avg_pace ?? null,
    enhancedAvgSpeed: dto.enhanced_avg_speed ?? null,
    totalAscent: dto.total_ascent ?? null,
    avgHeartRate: dto.avg_heart_rate ?? null,
    avgCadence: dto.avg_cadence ?? null,
    totalCycles: dto.total_cycles ?? null,
    intensity: dto.intensity ?? null,
  }
}

/**
 * Fetches a single activity by id for the signed-in viewer. Returns `null`
 * when the activity is missing or not visible to them.
 *
 * @param id - Activity identifier.
 * @returns The activity, or `null` when not found/accessible.
 */
export async function fetchActivity(id: string): Promise<Activity | null> {
  try {
    const dto = await apiFetch<ActivityDto | null>(`/activities/${id}`)
    return dto ? mapActivity(dto) : null
  } catch (error) {
    if (isProblem(error, 'not-found', 'validation-failed')) {
      return null
    }
    throw error
  }
}

/**
 * Maps one child collection of a detail response to its rows, or `null` when the response held only
 * its first page (so the collection must be read in full from its own route).
 *
 * @param page - The collection's page envelope.
 * @param map - Maps one row to the domain model.
 * @returns Every row, or `null` for an incomplete collection.
 */
function completeRows<Dto, T>(page: ChildPage<Dto>, map: (dto: Dto) => T): T[] | null {
  return page.next ? null : (page.items ?? []).map(map)
}

/**
 * Fetches an activity together with its laps, pool lengths, sets, climbs, best efforts, workout steps and legs in
 * one request (auth or public endpoint; the public one carries no best efforts), so the page needs
 * neither the activity before the collections nor a request for each. Returns `null` when the activity is missing or not publicly shareable.
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity and each collection that arrived in full, or `null` when not found/accessible.
 */
export async function fetchActivityDetail(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityDetail | null> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/detail`,
    `/public/activities/${id}/detail`,
  )
  try {
    const dto = await apiFetch<Schemas['ActivityDetailRead'] | Schemas['PublicActivityDetailRead']>(
      path,
      {
        auth: context.authenticated,
        signal: context.signal,
      },
    )
    // Best efforts are served to signed-in viewers only.
    const bestEfforts = 'best_efforts' in dto ? dto.best_efforts : null
    return {
      activity: mapActivity(dto.activity),
      laps: completeRows(dto.laps, mapActivityLap),
      lengths: completeRows(dto.lengths, mapActivityLength),
      sets: completeRows(dto.sets, mapActivitySet),
      climbs: completeRows(dto.climbs, mapActivityClimb),
      bestEfforts: bestEfforts ? completeRows(bestEfforts, mapActivityBestEffort) : null,
      workoutSteps: completeRows(dto.workout_steps, mapActivityWorkoutStep),
      legs: completeRows(dto.legs, mapActivitySummary),
      owner: dto.owner ? mapActivityOwner(dto.owner) : null,
      originalFileFormat: dto.original_file_format ?? null,
      detailLock: {
        locked: dto.detail_locked,
        days: 'detail_days' in dto ? dto.detail_days : null,
        laps: dto.laps.detail_locked,
        lengths: dto.lengths.detail_locked,
        workout: dto.sets.detail_locked || dto.workout_steps.detail_locked,
        climbs: dto.climbs.detail_locked,
        bestEfforts: bestEfforts?.detail_locked ?? false,
      },
    }
  } catch (error) {
    if (isProblem(error, 'not-found', 'validation-failed')) {
      return null
    }
    throw error
  }
}

/**
 * Downloads the original file of one of the caller's activities. The timeout is disabled because
 * a large file can take a while to arrive.
 *
 * @param id - Activity identifier.
 * @param signal - Optional abort signal for cancellation.
 * @returns The file as a {@link Blob}.
 * @throws {HttpError} When the activity has no original file or is not the caller's.
 */
export function downloadActivityFile(id: string, signal?: AbortSignal): Promise<Blob> {
  return apiFetch<Blob>(`/activities/${id}/file`, { responseType: 'blob', timeoutMs: 0, signal })
}

/** How often the job fetching an activity's original file from Garmin Connect again is read. */
const GARMIN_REFETCH_POLL_MS = 1_500

/** How long that job is followed before giving up on it. */
const GARMIN_REFETCH_TIMEOUT_MS = 120_000

/**
 * Fetches the original file of one of the caller's Garmin Connect activities again, for one whose
 * file is missing, and follows the queued job until it finishes. Legs of a Garmin Connect
 * multisport activity stored on their own are grouped under a new multisport activity that keeps
 * the file.
 *
 * @param id - Activity identifier.
 * @returns The activity read again; its `parentActivityId` names the multisport activity it was
 *   grouped under, if any. `null` when it is gone.
 * @throws {HttpError} When the request is refused: 409 for a leg, an activity not from Garmin
 *   Connect, a server that keeps no files, or while another refetch runs.
 * @throws {Error} When the job fails on the server or does not finish in time.
 */
export async function refetchActivityFileFromGarmin(id: string): Promise<Activity | null> {
  const queued = await apiFetch<Schemas['GarminSyncStatus']>(
    `/garmin/activities/${id}/refetch-file`,
    { method: 'POST' },
  )
  let job: JobOf<'garmin_sync_activity_file'>
  try {
    job = await followJob<'garmin_sync_activity_file'>(queued.id, {
      intervalMs: GARMIN_REFETCH_POLL_MS,
      timeoutMs: GARMIN_REFETCH_TIMEOUT_MS,
    })
  } catch (error) {
    throw error instanceof JobTimeoutError
      ? new Error('Fetching the original file from Garmin Connect did not finish in time')
      : error
  }
  if (job.status === 'failed') {
    throw new Error('Fetching the original file from Garmin Connect failed')
  }
  return fetchActivity(id)
}

/**
 * Downloads one of the caller's activities written as a GPX or TCX file. The timeout is disabled
 * because the server writes a long activity a sample at a time.
 *
 * @param id - Activity identifier.
 * @param format - The file format.
 * @param signal - Optional abort signal for cancellation.
 * @returns The file as a {@link Blob}.
 * @throws {HttpError} When the activity is not the caller's, or has no position for a GPX file.
 */
export function exportActivityFile(
  id: string,
  format: ActivityExportFormat,
  signal?: AbortSignal,
): Promise<Blob> {
  const params = new URLSearchParams({ format })
  return apiFetch<Blob>(`/activities/${id}/export?${params.toString()}`, {
    responseType: 'blob',
    timeoutMs: 0,
    signal,
  })
}

/** A timeframe accepted by the activity stats endpoints. */
export type ActivityStatsTimeframe = Schemas['StatsPeriod']

/**
 * Fetches one slice of the activity feed, newest first: the activities of the people the viewer
 * follows, or the viewer's own. Authenticated-only.
 *
 * Keyset- rather than offset-paginated: the feed takes inserts at the head
 * continuously, so paging by offset would repeat the boundary activity and skip
 * whatever it displaced.
 *
 * @param cursor - Opaque cursor from the previous slice, or null to start.
 * @param numRecords - Slice size.
 * @param scope - `following` for the followed users' activities, `mine` for the viewer's own.
 * @param signal - Optional abort signal for cancellation.
 * @returns The slice's activities, the cursor for the next one, and each owner's profile.
 * @throws {HttpError} When the request fails.
 */
export async function fetchFollowersActivities(
  cursor: string | null,
  numRecords: number,
  scope: Schemas['FeedScope'],
  signal?: AbortSignal,
): Promise<ActivityFeedSlice> {
  const params = new URLSearchParams({ num_records: String(numRecords), scope })
  if (cursor) {
    params.set('cursor', cursor)
  }
  const slice = await apiFetch<Schemas['ActivityFeedPage']>(
    `/activities/feed?${params.toString()}`,
    { signal },
  )
  const items = (slice.items ?? []).map(mapActivitySummary)
  return {
    items,
    nextCursor: slice.next_cursor ?? null,
    owners: mapEmbeddedUsers(
      items.flatMap((activity) => (activity.userId === null ? [] : [activity.userId])),
      slice.users,
      mapActivityOwner,
    ),
  }
}

/**
 * The week-browser bucket that holds everything older than the dated weeks: it
 * has no start date, only an end date just before the previous bucket begins.
 */
export const OLDEST_WEEK_BUCKET = 51

/**
 * Fetches a page of a user's activities for a single week, newest first. Week `0` is the
 * current week and each increment steps one week into the past. Weeks begin on the viewer's first day of the
 * week, using the viewer's local calendar; {@link OLDEST_WEEK_BUCKET} reaches
 * back without limit. Authenticated-only; the backend applies the viewer's
 * visibility rules.
 *
 * @param userId - The profile owner's user id.
 * @param week - Week offset (0 = this week).
 * @param firstDayOfWeek - The viewer's configured first weekday.
 * @param page - The 1-based page to read.
 * @param signal - Optional abort signal for cancellation.
 * @returns The page's activities, mapped to the clean model, and the number of the page after it.
 * @throws {HttpError} When the request fails.
 */
export async function fetchUserWeekActivities(
  userId: string,
  week: number,
  firstDayOfWeek: Schemas['WeekDay'],
  page: number,
  signal?: AbortSignal,
): Promise<WeekActivitiesPage> {
  const { start, end } = pastWeekRange(week, firstDayOfWeek)
  const params = new URLSearchParams()
  if (week < OLDEST_WEEK_BUCKET) {
    params.set('start_date', start)
  }
  params.set('end_date', end)
  params.set('page_number', String(page))
  params.set('num_records', String(MAX_PAGE_SIZE))
  const page_ = await apiFetch<Schemas['Page_ActivitySummaryRead_']>(
    `/users/${userId}/activities?${params.toString()}`,
    { signal },
  )
  return { items: (page_.items ?? []).map(mapActivitySummary), nextPage: page_.next ?? null }
}

/** Backend-validated sortable columns for the user activities list. */
export type ActivitySortBy =
  | 'type'
  | 'name'
  | 'location'
  | 'start_time'
  | 'duration'
  | 'distance'
  | 'pace'
  | 'calories'
  | 'elevation'
  | 'average_hr'

/** Sort direction for the user activities list. */
export type ActivitySortOrder = 'asc' | 'desc'

/** Server-side filters for the user activities list. */
export interface ActivityListFilters {
  /** Activity types an activity may be of; empty for all types. */
  types: ActivityType[]
  /** Inclusive start date (`YYYY-MM-DD`), or `null`. */
  startDate: string | null
  /** Inclusive end date (`YYYY-MM-DD`), or `null`. */
  endDate: string | null
  /** Case-insensitive name/location search, or `null`. */
  nameSearch: string | null
}

/** Page + filter + sort input for a user activities list request. */
export interface ActivityListParams {
  /** The list owner's user id (the authenticated viewer). */
  userId: string
  /** 1-based page number. */
  page: number
  /** Page size (records per page). */
  numRecords: number
  /** The active server-side filters. */
  filters: ActivityListFilters
  /** The column to sort by. */
  sortBy: ActivitySortBy
  /** The sort direction. */
  sortOrder: ActivitySortOrder
}

/**
 * Appends the shared activity list/count filter query parameters in a stable
 * order, omitting empty values so the query string only carries active filters.
 *
 * @param params - The target search params (mutated in place).
 * @param filters - The active filters.
 */
function appendActivityFilters(params: URLSearchParams, filters: ActivityListFilters): void {
  for (const type of filters.types) {
    params.append('type', type)
  }
  if (filters.startDate) {
    params.set('start_date', filters.startDate)
  }
  if (filters.endDate) {
    params.set('end_date', filters.endDate)
  }
  const name = filters.nameSearch?.trim()
  if (name) {
    params.set('name_contains', name)
  }
}

/**
 * Fetches one filtered, sorted page of a user's own activities together with the
 * total matching count, powering the activities list view. The backend returns
 * both in a single page envelope, so the filters cannot drift between a list and
 * a separate count request. Authenticated-only.
 *
 * @param params - The list owner, page, size, filters, and sort.
 * @param signal - Optional abort signal for cancellation.
 * @returns The page's activities (mapped) plus the total matching count.
 * @throws {HttpError} When the request fails.
 */
export async function fetchUserActivitiesPage(
  { page, numRecords, filters, sortBy, sortOrder }: ActivityListParams,
  signal?: AbortSignal,
): Promise<ActivitiesPage> {
  const listParams = new URLSearchParams()
  appendActivityFilters(listParams, filters)
  listParams.set('sort_by', sortBy)
  listParams.set('sort_order', sortOrder)
  listParams.set('page_number', String(page))
  listParams.set('num_records', String(numRecords))

  const page_ = await apiFetch<Schemas['Page_ActivitySummaryRead_']>(
    `/activities?${listParams.toString()}`,
    {
      signal,
    },
  )

  return { records: (page_.items ?? []).map(mapActivitySummary), total: page_.total }
}

/**
 * Fetches the activity types the authenticated user owns, ordered as the backend
 * returns them. Backs the activity and summary type filters, so they only offer
 * types the user has.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The activity types the user has recorded.
 * @throws {HttpError} When the request fails.
 */
export async function fetchUserActivityTypes(signal?: AbortSignal): Promise<ActivityType[]> {
  const types = await apiFetch<Partial<Record<ActivityType, string>> | null>('/activities/types', {
    signal,
  })
  return Object.keys(types ?? {}).filter(isActivityType)
}

/**
 * Fetches every activity the authenticated user recorded between two dates, each on the day of the timezone it was
 * recorded in.
 *
 * @param range - The first and the last day.
 * @param signal - Optional abort signal for cancellation.
 * @returns The activities, oldest first; a multisport activity is one entry, without its legs.
 * @throws {HttpError} When a request fails.
 */
export async function fetchActivitiesInRange(
  { startDate, endDate }: PeriodRange,
  signal?: AbortSignal,
): Promise<ActivitySummary[]> {
  const params = new URLSearchParams({
    start_date: startDate,
    end_date: endDate,
    sort_by: 'start_time',
    sort_order: 'asc',
  })
  const dtos = await fetchAllPages<Schemas['ActivitySummaryRead']>('/activities', params, {
    signal,
  })
  return dtos.map(mapActivitySummary)
}

/**
 * Maps one activity of the global map to its model, decoding its own track and each leg's into a line.
 *
 * @param dto - The activity, its track and its legs as the API returns them.
 * @returns The activity with a decoded line per track, each in the sport it was recorded in, and the type of every
 *   leg, those without a track included.
 */
export function mapActivityTrack(dto: ActivityTrackDto): ActivityTrack {
  const tracks = [{ activity_type: dto.activity_type, track: dto.track }, ...dto.legs]
  return {
    activityId: dto.activity_id,
    activityType: dto.activity_type,
    name: dto.name,
    distance: dto.distance,
    totalTimerTime: dto.total_timer_time,
    startTime: dto.started_at,
    endTime: dto.ended_at,
    startDate: dto.start_date,
    endDate: dto.end_date,
    lines: tracks.flatMap(({ activity_type, track }) =>
      track === null ? [] : [{ activityType: activity_type, points: decodePolyline(track) }],
    ),
    legTypes: dto.legs.map((leg) => leg.activity_type),
    detailLocked: dto.detail_locked,
  }
}

/**
 * Fetches one slice of the simplified tracks of the signed-in viewer's own activities, for the
 * global map, at the largest page size. A slice counts activities, so one can hold no track and
 * still lead to the next. A slice the rate limit refuses with the seconds to wait is asked for again
 * once they are over, so a large account loads more slowly rather than not at all.
 *
 * @param cursor - The `next_cursor` of the previous slice, or `null` for the first.
 * @param signal - Optional abort signal for cancellation, which also ends a wait.
 * @returns The slice's tracks, newest first, and the cursor of the next slice.
 * @throws {HttpError} When the request fails other than by a refusal that names its wait.
 * @throws The signal's reason when it aborts.
 */
export async function fetchActivityTrackSlice(
  cursor: string | null,
  signal?: AbortSignal,
): Promise<ActivityTrackSlice> {
  const params = new URLSearchParams({ num_records: String(MAX_PAGE_SIZE) })
  if (cursor) {
    params.set('cursor', cursor)
  }
  const path = `/activities/tracks?${params.toString()}`
  for (;;) {
    try {
      const slice = await apiFetch<ActivityTrackPageDto>(path, { signal })
      return {
        tracks: slice.items.map(mapActivityTrack),
        nextCursor: slice.next_cursor ?? null,
        detailDays: slice.detail_days,
      }
    } catch (error) {
      if (!isProblem(error, 'too-many-requests') || error.retryAfterSeconds === null) {
        throw error
      }
      await abortableDelay(error.retryAfterSeconds * 1000, signal)
    }
  }
}

/**
 * Waits for a time, ending early when the signal aborts.
 *
 * @param ms - The time to wait, in milliseconds.
 * @param signal - Optional abort signal that ends the wait.
 * @returns A promise that resolves once the time is over.
 * @throws The signal's reason when it aborts during the wait.
 */
function abortableDelay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer)
      reject(signal?.reason)
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

/**
 * Fetches a user's per-sport aggregated stats for the current week or month,
 * powering the home dashboard's distance/time/calories summary.
 *
 * Sends the viewer's local calendar date so the backend resolves "this week" /
 * "this month" against their calendar rather than the server's UTC one.
 *
 * @param userId - The user whose stats to fetch.
 * @param timeframe - `week` (this week) or `month` (this month).
 * @param signal - Optional abort signal for cancellation.
 * @returns The per-sport stats (an empty object when the user has no activity).
 * @throws {HttpError} When the request fails.
 */
export async function fetchActivityStats(
  userId: string,
  timeframe: ActivityStatsTimeframe,
  signal?: AbortSignal,
): Promise<ActivityStats> {
  const params = new URLSearchParams({ period: timeframe, date: todayIsoDate() })
  const stats = await apiFetch<ActivityStats | null>(
    `/users/${userId}/activities/stats?${params.toString()}`,
    { signal },
  )
  return stats ?? {}
}

/**
 * Queues a refresh of the viewer's linked-integration activities (Strava /
 * Garmin Connect). Authenticated-only.
 *
 * Resolves as soon as the sync is queued, not when it finishes: the endpoint
 * answers `202` and pulls the providers on a background worker, so the caller
 * must follow the job (`followJob`) for the outcome.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The accepted refresh job, in the pending state.
 * @throws {HttpError} When the request fails.
 */
export async function refreshActivities(signal?: AbortSignal): Promise<ActivityIngestionJob> {
  return apiFetch<ActivityIngestionJob>('/activities/refresh', { method: 'POST', signal })
}

/**
 * Fetches an activity's samples (auth or public endpoint) in one request. The server averages a
 * longer activity into {@link STREAM_MAX_POINTS} equal-time buckets.
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's streams, or `null` when it is missing or not readable.
 * @throws {HttpError} When the request fails for any other reason.
 */
export async function fetchActivityStreams(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityStreams | null> {
  const query = `?max_points=${STREAM_MAX_POINTS}`
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/streams${query}`,
    `/public/activities/${id}/streams${query}`,
  )
  try {
    const dto = await apiFetch<ActivitySamplesDto>(path, {
      auth: context.authenticated,
      signal: context.signal,
    })
    return mapActivityStreams(dto)
  } catch (error) {
    if (isProblem(error, 'not-found')) {
      return null
    }
    throw error
  }
}

/**
 * Fetches all laps for an activity (auth or public endpoint).
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's laps.
 */
export async function fetchActivityLaps(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityLap[]> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/laps`,
    `/public/activities/${id}/laps`,
  )
  const dtos = await fetchAllChildRows<ActivityLapDto>(path, context)
  return dtos.map(mapActivityLap)
}

/**
 * Fetches the legs of a multisport activity, earliest start first (auth or public endpoint). An
 * activity with no legs, or one the viewer cannot read, has none.
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's legs as list rows.
 */
export async function fetchActivityLegs(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivitySummary[]> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/legs`,
    `/public/activities/${id}/legs`,
  )
  const dtos = await fetchAllChildRows<ActivitySummaryDto>(path, context)
  return dtos.map(mapActivitySummary)
}

/**
 * Maps a workout-step DTO to the domain model.
 *
 * @param dto - The workout-step wire payload.
 * @returns The workout-step domain model.
 */
export function mapActivityWorkoutStep(dto: ActivityWorkoutStepDto): ActivityWorkoutStep {
  return {
    durationType: dto.duration_type ?? null,
    durationValue: dto.duration_value ?? null,
    exerciseCategory: dto.exercise_category ?? null,
    exerciseCategoryKey: dto.exercise_category_key ?? null,
    exerciseName: dto.exercise_name ?? null,
    exerciseNameKey: dto.exercise_name_key ?? null,
    exerciseWeight: dto.exercise_weight ?? null,
    intensity: dto.intensity ?? null,
    messageIndex: dto.message_index,
    name: dto.name ?? null,
    secondaryTargetValue: dto.secondary_target_value ?? null,
    targetType: dto.target_type ?? null,
    targetValue: dto.target_value ?? null,
  }
}

/**
 * Maps a workout-set DTO to the domain model.
 *
 * @param dto - The workout-set wire payload.
 * @returns The workout-set domain model.
 */
export function mapActivitySet(dto: ActivitySetDto): ActivityWorkoutSet {
  return {
    id: dto.id,
    category: dto.category ?? null,
    categoryKey: dto.category_key ?? null,
    categorySubtype: dto.category_subtype ?? null,
    categorySubtypeKey: dto.category_subtype_key ?? null,
    duration: dto.duration,
    repetitions: dto.repetitions ?? null,
    setType: dto.set_type,
    weight: dto.weight ?? null,
  }
}

/**
 * Maps a pool length DTO to the domain model.
 *
 * @param dto - The length wire payload.
 * @returns The length domain model.
 */
export function mapActivityLength(dto: ActivityLengthDto): ActivityLength {
  return {
    id: dto.id,
    number: dto.number,
    lapNumber: dto.lap_number ?? null,
    duration: dto.duration ?? null,
    strokes: dto.strokes ?? null,
    swimStroke: dto.swim_stroke ?? null,
  }
}

/**
 * Maps a climb DTO to the domain model.
 *
 * @param dto - The climb wire payload.
 * @returns The climb domain model.
 */
export function mapActivityClimb(dto: ActivityClimbDto): ActivityClimb {
  return {
    id: dto.id,
    duration: dto.duration ?? null,
    gradeScale: dto.grade_scale ?? null,
    grade: dto.grade ?? null,
    gradeRank: dto.grade_rank ?? null,
    completed: dto.completed ?? null,
    sent: dto.sent ?? null,
    falls: dto.falls ?? null,
  }
}

/**
 * Fetches an activity's planned workout steps (auth or public endpoint).
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's workout steps.
 */
export async function fetchActivityWorkoutSteps(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityWorkoutStep[]> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/workout-steps`,
    `/public/activities/${id}/workout-steps`,
  )
  const dtos = await fetchAllChildRows<ActivityWorkoutStepDto>(path, context)
  return dtos.map(mapActivityWorkoutStep)
}

/**
 * Fetches an activity's performed workout sets (auth or public endpoint).
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's workout sets.
 */
export async function fetchActivitySets(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityWorkoutSet[]> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/sets`,
    `/public/activities/${id}/sets`,
  )
  const dtos = await fetchAllChildRows<ActivitySetDto>(path, context)
  return dtos.map(mapActivitySet)
}

/**
 * Fetches an activity's pool lengths (auth or public endpoint).
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's lengths, in the order they were swum.
 */
export async function fetchActivityLengths(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityLength[]> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/lengths`,
    `/public/activities/${id}/lengths`,
  )
  const dtos = await fetchAllChildRows<ActivityLengthDto>(path, context)
  return dtos.map(mapActivityLength)
}

/**
 * Fetches an activity's climbs (auth or public endpoint).
 *
 * @param id - Activity identifier.
 * @param context - Auth + cancellation context.
 * @returns The activity's climbs, in start order.
 */
export async function fetchActivityClimbs(
  id: string,
  context: ActivityFetchContext,
): Promise<ActivityClimb[]> {
  const path = resourcePath(
    context.authenticated,
    `/activities/${id}/climbs`,
    `/public/activities/${id}/climbs`,
  )
  const dtos = await fetchAllChildRows<ActivityClimbDto>(path, context)
  return dtos.map(mapActivityClimb)
}

/**
 * Replaces the gear associated with an activity, or clears it with an empty list,
 * via a partial `PATCH /activities/{id}` update.
 *
 * @param activity - The activity to update (supplies its id and version).
 * @param gearIds - The gear to associate, at most one of each gear type; empty to remove it all.
 * @returns The updated activity domain model.
 * @throws {HttpError} When the update fails, including 412 when the copy is stale.
 */
export async function setActivityGear(activity: Activity, gearIds: string[]): Promise<Activity> {
  const body: ActivityEditDto = { gear_ids: gearIds }
  const dto = await apiFetch<ActivityDto>(`/activities/${activity.id}`, {
    method: 'PATCH',
    body: JSON.stringify(body),
    headers: ifMatchHeaders(activity.version),
  })
  return mapActivity(dto)
}

/**
 * Permanently deletes an activity owned by the current user.
 *
 * @param id - Activity identifier.
 * @param version - The activity version the caller read, for `If-Match`.
 * @throws {HttpError} When the delete fails (e.g. not found, not owned, or `412` when stale).
 */
export async function deleteActivity(id: string, version: number): Promise<void> {
  await apiFetch(`/activities/${id}`, { method: 'DELETE', headers: ifMatchHeaders(version) })
}

/**
 * Cuts an activity to a stretch of its recording, or hands back the whole of it, through
 * `POST /activities/{id}/trim`. The server recomputes what the activity says about itself from the
 * samples it keeps, so the answer is the activity's new values rather than the bounds sent.
 *
 * @param activity - The activity, for its id and the version its read carried.
 * @param window - The first and last sample offset to keep in milliseconds from the recording's
 *   start, or `null` to keep every sample again.
 * @returns The trimmed activity domain model.
 * @throws {HttpError} When the trim fails: `412` when the version is stale, `409` when the activity
 *   holds nothing a cut could apply to, `400` when the window keeps no sample.
 */
export async function trimActivity(
  activity: Activity,
  window: TrimWindow | null,
): Promise<Activity> {
  const body: Schemas['TrimActivity'] = {
    trim_start_ms: window?.startMs ?? null,
    trim_end_ms: window?.endMs ?? null,
  }
  const dto = await apiFetch<ActivityDto>(`/activities/${activity.id}/trim`, {
    method: 'POST',
    body: JSON.stringify(body),
    headers: ifMatchHeaders(activity.version),
  })
  return mapActivity(dto)
}

/**
 * Asks the server what an activity would say about itself if it kept a stretch
 * of its recording, through `GET /activities/{id}/trim-preview`. The answer is
 * computed from the kept samples by the same analysis the trim runs, so the
 * figures are the ones pressing Trim stores. Nothing is written and no version
 * moves, so no `If-Match` is sent and the call may be repeated as a handle moves.
 *
 * @param id - Activity identifier.
 * @param window - The first and last sample offset to keep in milliseconds from the recording's start.
 * @param signal - Abort signal, so a superseded question stops costing anything.
 * @returns The values the trim would store.
 * @throws {HttpError} `409` when the activity holds nothing a cut could apply to, `400` when the
 *   window keeps no sample.
 */
export async function fetchTrimPreview(
  id: string,
  window: TrimWindow,
  signal?: AbortSignal,
): Promise<TrimPreview> {
  const params = new URLSearchParams({
    trim_start_ms: String(window.startMs),
    trim_end_ms: String(window.endMs),
  })
  const dto = await apiFetch<Schemas['TrimPreview']>(
    `/activities/${id}/trim-preview?${params.toString()}`,
    { signal },
  )
  return {
    distance: dto.distance,
    totalElapsedTime: dto.total_elapsed_time ?? null,
    totalTimerTime: dto.total_timer_time ?? null,
    pace: dto.pace ?? null,
    averageSpeed: dto.average_speed ?? null,
    maxSpeed: dto.max_speed ?? null,
    elevationGain: dto.elevation_gain ?? null,
    elevationLoss: dto.elevation_loss ?? null,
    averageHr: dto.average_hr ?? null,
    maxHr: dto.max_hr ?? null,
    averagePower: dto.average_power ?? null,
    maxPower: dto.max_power ?? null,
    normalizedPower: dto.normalized_power ?? null,
    averageCadence: dto.average_cadence ?? null,
    maxCadence: dto.max_cadence ?? null,
    totalCycles: dto.total_cycles ?? null,
    calories: dto.calories ?? null,
    caloriesMethod: dto.calories_method ?? null,
  }
}

/** How often the bulk visibility edit is checked while it runs. */
const BULK_EDIT_POLL_MS = 2_000

/** How long the bulk visibility edit is followed before giving up. */
const BULK_EDIT_TIMEOUT_MS = 10 * 60_000

/**
 * Changes the visibility of every existing activity owned by the current user.
 * New activities keep using the profile default configured separately. The server
 * queues the edit, because it can touch a whole library, so this follows the queued
 * job until it finishes.
 *
 * @param visibility - The visibility to apply to all existing activities.
 * @throws {HttpError} When the request is refused (e.g. an edit is already running).
 * @throws {Error} When the edit fails on the server or does not finish in time.
 */
export async function updateUserActivitiesVisibility(
  visibility: Schemas['ActivityVisibility'],
): Promise<void> {
  const queued = await apiFetch<Schemas['ActivitiesBulkEditStatus']>('/activities', {
    method: 'PATCH',
    body: JSON.stringify({ visibility }),
  })
  let job: JobOf<'activities_bulk_edit'>
  try {
    job = await followJob<'activities_bulk_edit'>(queued.id, {
      intervalMs: BULK_EDIT_POLL_MS,
      timeoutMs: BULK_EDIT_TIMEOUT_MS,
    })
  } catch (error) {
    throw error instanceof JobTimeoutError
      ? new Error('Updating the activities visibility did not finish in time')
      : error
  }
  if (job.status === 'failed') {
    throw new Error('Updating the activities visibility failed')
  }
}

/**
 * Applies a full edit to an activity via `PATCH /activities/{id}`. Empty
 * description / private notes are sent as `null` to clear them; the remaining
 * fields are sent so the partial update (backend `exclude_unset`) applies every
 * editable value. The measured fields (distance, start, duration, elevation, calories) go only when
 * the caller set them, which the server takes only for an activity entered by hand.
 *
 * @param id - Activity identifier.
 * @param input - The edited field values from the form.
 * @param version - The row version the form was loaded at, for `If-Match`.
 * @returns The updated activity domain model.
 * @throws {HttpError} When the update fails, including 412 when the copy is stale, and 409 when a
 *   recording measured the activity (`measured-by-recording`) or the new time is the effort of
 *   another activity (`same-effort-exists`).
 */
export async function editActivity(
  id: string,
  input: ActivityEditInput,
  version: number,
): Promise<Activity> {
  // An `undefined` field is left out of the JSON body, so the server never sees it.
  const body: ActivityEditDto = {
    name: input.name,
    activity_type: input.activityType,
    description: input.description.trim() ? input.description : null,
    private_notes: input.privateNotes.trim() ? input.privateNotes : null,
    visibility: input.visibility,
    is_hidden: input.isHidden,
    excluded_from_thresholds: input.excludedFromThresholds,
    hide_start_time: input.hideStartTime,
    hide_location: input.hideLocation,
    hide_map: input.hideMap,
    hide_hr: input.hideHr,
    hide_power: input.hidePower,
    hide_cadence: input.hideCadence,
    hide_elevation: input.hideElevation,
    hide_speed: input.hideSpeed,
    hide_pace: input.hidePace,
    hide_laps: input.hideLaps,
    hide_workout_sets_steps: input.hideWorkoutSetsSteps,
    hide_gear: input.hideGear,
    hide_photos: input.hidePhotos,
    hide_calories: input.hideCalories,
    distance: input.distance,
    start_time: input.startTime,
    duration_seconds: input.durationSeconds,
    elevation_gain: input.elevationGain,
    calories: input.calories,
    workout_rpe: input.workoutRpe,
    workout_feeling: input.workoutFeeling,
  }
  const dto = await apiFetch<ActivityDto>(`/activities/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(body),
    headers: ifMatchHeaders(version),
  })
  return mapActivity(dto)
}

/**
 * Creates an activity from what the athlete entered by hand via `POST /activities`. Optional values
 * the athlete left empty are left out of the request, so the server applies its defaults (the
 * athlete's privacy defaults, the default gear of the sport, estimated calories). The request
 * carries an `Idempotency-Key`, so the replay after a token refresh cannot create it twice.
 *
 * @param input - The entered values.
 * @returns The created activity domain model.
 * @throws {HttpError} When the request fails, including 409 `same-effort-exists` (naming the
 *   overlapping activity in {@link HttpError.activityId}) and 422 for a refused value.
 */
export async function createManualActivity(input: ManualActivityInput): Promise<Activity> {
  const body: ManualActivityDto = {
    name: input.name,
    activity_type: input.activityType,
    start_time: input.startTime,
    timezone: input.timezone,
    duration_seconds: input.durationSeconds,
    distance: input.distance,
    elevation_gain: input.elevationGain ?? undefined,
    calories: input.calories ?? undefined,
    workout_rpe: input.workoutRpe ?? undefined,
    workout_feeling: input.workoutFeeling ?? undefined,
    description: input.description.trim() ? input.description : undefined,
    private_notes: input.privateNotes.trim() ? input.privateNotes : undefined,
    visibility: input.visibility ?? undefined,
    gear_ids: input.gearIds ?? undefined,
  }
  const dto = await apiFetch<ActivityDto>('/activities', {
    method: 'POST',
    body: JSON.stringify(body),
    idempotent: true,
  })
  return mapActivity(dto)
}
