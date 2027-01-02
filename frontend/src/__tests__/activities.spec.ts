import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ActivityDto, ActivityLapDto, ActivitySamplesDto } from '@/features/activities/types'

import { apiFetch } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'
import {
  createManualActivity,
  deleteActivity,
  editActivity,
  fetchActivity,
  downloadActivityFile,
  exportActivityFile,
  fetchActivityDetail,
  fetchActivityLaps,
  fetchActivityLegs,
  fetchActivityStats,
  fetchActivityStreams,
  fetchFollowersActivities,
  fetchUserActivitiesPage,
  fetchUserActivityTypes,
  fetchUserWeekActivities,
  mapActivity,
  mapActivitySummary,
  mapActivityLap,
  mapActivityStreams,
  refetchActivityFileFromGarmin,
  setActivityGear,
  trimActivity,
  updateUserActivitiesVisibility,
} from '@/features/activities/services/activities'
import { makeActivityBestEffortDto, makeActivityRecordDto } from './fixtures/bestEfforts'
import { activityUuid, userUuid } from './fixtures/activity'

const ACTIVITY_ID = activityUuid(5)

vi.mock('@/services/http', () => {
  class HttpError extends Error {
    constructor(
      readonly status: number,
      statusText: string,
      readonly detail: unknown = null,
      readonly type: string | null = null,
    ) {
      super(`HTTP ${status} ${statusText}`)
      this.name = 'HttpError'
    }
  }
  return { apiFetch: vi.fn<typeof apiFetch>(), HttpError }
})

const activityDto: ActivityDto = {
  id: ACTIVITY_ID,
  version: 3,
  user_id: userUuid(7),
  name: 'Morning run',
  description: 'Felt great',
  activity_type: 'run',
  distance: 10000,
  is_hidden: false,
  visibility: 'followers',
  total_elapsed_time: 3600,
  total_timer_time: 3500,
  average_hr: 150,
  hide_hr: true,
  strava_activity_id: 999,
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

describe('mapActivity', () => {
  it('maps wire fields and collapses nullable defaults', () => {
    const activity = mapActivity(activityDto)
    expect(activity).toMatchObject({
      id: ACTIVITY_ID,
      userId: userUuid(7),
      name: 'Morning run',
      description: 'Felt great',
      activityType: 'run',
      visibility: 'followers',
      distance: 10000,
      averageHr: 150,
      stravaActivityId: 999,
    })
    expect(activity.privacy.hideHr).toBe(true)
    expect(activity.privacy.hideMap).toBe(false)
  })

  it('maps the perceived effort and the feeling, which are null when the server sends none', () => {
    const rated = mapActivity({ ...activityDto, workout_rpe: 60, workout_feeling: 0 })
    expect(rated).toMatchObject({ workoutRpe: 60, workoutFeeling: 0 })
    expect(mapActivity(activityDto)).toMatchObject({ workoutRpe: null, workoutFeeling: null })
  })

  it('maps the embedded media, and defaults it to none', () => {
    const media = [
      {
        id: activityUuid(9),
        activity_id: ACTIVITY_ID,
        media_type: 'photo' as const,
        url: `/media/${ACTIVITY_ID}/${activityUuid(9)}?t=abc`,
        latitude: null,
        longitude: null,
        taken_at: null,
      },
    ]
    expect(mapActivity({ ...activityDto, media }).media).toEqual([
      expect.objectContaining({ id: activityUuid(9), activityId: ACTIVITY_ID }),
    ])
    expect(mapActivity(activityDto).media).toEqual([])
  })

  it('defaults a missing visibility', () => {
    const activity = mapActivity({ ...activityDto, visibility: null })
    expect(activity.visibility).toBe('public')
  })

  it('maps where the calories came from and whether they are hidden', () => {
    const activity = mapActivity({
      ...activityDto,
      calories: 520,
      calories_method: 'heart_rate',
      hide_calories: true,
    })
    expect(activity.caloriesMethod).toBe('heart_rate')
    expect(activity.privacy.hideCalories).toBe(true)
    expect(mapActivity(activityDto).caloriesMethod).toBeNull()
    expect(mapActivity(activityDto).privacy.hideCalories).toBe(false)
  })
})

describe('mapActivitySummary', () => {
  it('maps the list fields and has no private notes', () => {
    const dto: ActivityDto = { ...activityDto, private_notes: 'secret' }
    const summary = mapActivitySummary(dto)

    expect(summary).toMatchObject({
      id: ACTIVITY_ID,
      userId: userUuid(7),
      name: 'Morning run',
      version: 3,
    })
    expect(summary.privacy.hideHr).toBe(true)
    expect(summary).not.toHaveProperty('privateNotes')
  })

  it('maps the parent of a leg, and null for every other activity', () => {
    expect(
      mapActivitySummary({ ...activityDto, parent_activity_id: activityUuid(2) }),
    ).toMatchObject({
      parentActivityId: activityUuid(2),
    })
    expect(mapActivitySummary(activityDto).parentActivityId).toBeNull()
  })

  it('is the base the full mapper builds on', () => {
    const dto: ActivityDto = {
      ...activityDto,
      private_notes: 'secret',
      excluded_from_thresholds: true,
    }
    const { privateNotes, excludedFromThresholds, sourceKinds, upload, ...rest } = mapActivity(dto)

    expect(privateNotes).toBe('secret')
    expect(excludedFromThresholds).toBe(true)
    expect(sourceKinds).toEqual([])
    expect(upload).toBeNull()
    expect(rest).toEqual(mapActivitySummary(dto))
    expect(mapActivity(activityDto).privateNotes).toBeNull()
    expect(
      mapActivity({ ...activityDto, excluded_from_thresholds: null }).excludedFromThresholds,
    ).toBe(false)
  })

  it('maps the places the activity took, and none when the response carries none', () => {
    const records = [
      makeActivityRecordDto({
        rank_when_set: 2,
        start_offset_seconds: 65,
        end_offset_seconds: 1265,
        thumbnail_position: { x: 0.25, y: 0.5 },
      }),
    ]

    expect(mapActivitySummary({ ...activityDto, records }).personalRecords).toEqual([
      {
        recordType: 'run_5k',
        activityId: activityUuid(1),
        elapsedSeconds: 1200,
        distanceMeters: 5000,
        averagePowerWatts: null,
        elevationGainMeters: null,
        rankWhenSet: 2,
        startOffsetSeconds: 65,
        endOffsetSeconds: 1265,
        thumbnailPosition: { x: 0.25, y: 0.5 },
      },
    ])
    expect(mapActivitySummary(activityDto).personalRecords).toEqual([])
  })

  it('maps the goals the activity completed, and none when the response carries none', () => {
    const completed_goals = [
      {
        interval: 'weekly' as const,
        activity_type: 'run' as const,
        goal_type: 'distance' as const,
      },
    ]

    expect(mapActivitySummary({ ...activityDto, completed_goals }).completedGoals).toEqual([
      { interval: 'weekly', activityType: 'run', metric: 'distance' },
    ])
    expect(mapActivitySummary(activityDto).completedGoals).toEqual([])
  })
})

const SAMPLES_DTO: ActivitySamplesDto = {
  detail_locked: false,
  offsets_ms: [0, 1000, 3000],
  latitude: [38.7, null, 38.8],
  longitude: [-9.1, null, -9.2],
  elevation: [10, 11, null],
  heart_rate: [120, 130, 140],
  power: null,
  cadence: null,
  speed: [3, 3.5, 0],
  pace: [0.33, 0.28, null],
  temperature: null,
  distance: [0, 3.5, null],
  heart_rate_zones: null,
  power_zones: null,
  pace_zones: null,
  decoupling_percent: null,
}

describe('mapActivityStreams', () => {
  it('renames the channels, keeps nulls and leaves the zones null', () => {
    expect(mapActivityStreams(SAMPLES_DTO)).toEqual({
      offsetsMs: [0, 1000, 3000],
      latitude: [38.7, null, 38.8],
      longitude: [-9.1, null, -9.2],
      elevation: [10, 11, null],
      heartRate: [120, 130, 140],
      power: null,
      cadence: null,
      speed: [3, 3.5, 0],
      pace: [0.33, 0.28, null],
      temperature: null,
      distance: [0, 3.5, null],
      hrZones: null,
      powerZones: null,
      paceZones: null,
      decouplingPercent: null,
    })
  })

  it('decodes the heart_rate_zones block into ordered buckets', () => {
    const streams = mapActivityStreams({
      ...SAMPLES_DTO,
      heart_rate_zones: {
        method: 'percent_max_hr',
        zones: [
          { zone: 1, low: null, high: 100, percent: 25, time_seconds: 900 },
          { zone: 2, low: 100, high: 130, percent: 30, time_seconds: 1200 },
          { zone: 3, low: 130, high: 150, percent: 25, time_seconds: 900 },
          { zone: 4, low: 150, high: 170, percent: 15, time_seconds: 540 },
          { zone: 5, low: 170, high: null, percent: 5, time_seconds: 180 },
        ],
      },
    })
    expect(streams.hrZones).toHaveLength(5)
    expect(streams.hrZones?.[0]).toEqual({
      zone: 1,
      percent: 25,
      low: null,
      high: 100,
      timeSeconds: 900,
    })
    expect(streams.hrZones?.[4]).toEqual({
      zone: 5,
      percent: 5,
      low: 170,
      high: null,
      timeSeconds: 180,
    })
    expect(streams.powerZones).toBeNull()
    expect(streams.paceZones).toBeNull()
  })

  it('carries the decoupling', () => {
    expect(mapActivityStreams({ ...SAMPLES_DTO, decoupling_percent: 4.76 }).decouplingPercent).toBe(
      4.76,
    )
  })

  it('decodes the power_zones and pace_zones blocks the same way', () => {
    const streams = mapActivityStreams({
      ...SAMPLES_DTO,
      power_zones: {
        method: 'percent_ftp',
        zones: [
          { zone: 1, low: null, high: 140, percent: 60, time_seconds: 600 },
          { zone: 2, low: 140, high: null, percent: 40, time_seconds: 400 },
        ],
      },
      pace_zones: {
        method: 'percent_threshold_pace',
        zones: [
          { zone: 1, low: null, high: 2.5, percent: 70, time_seconds: 700 },
          { zone: 2, low: 2.5, high: null, percent: 30, time_seconds: 300 },
        ],
      },
    })
    expect(streams.powerZones).toEqual([
      { zone: 1, percent: 60, low: null, high: 140, timeSeconds: 600 },
      { zone: 2, percent: 40, low: 140, high: null, timeSeconds: 400 },
    ])
    expect(streams.paceZones).toEqual([
      { zone: 1, percent: 70, low: null, high: 2.5, timeSeconds: 700 },
      { zone: 2, percent: 30, low: 2.5, high: null, timeSeconds: 300 },
    ])
    expect(streams.hrZones).toBeNull()
  })
})

describe('mapActivityLap', () => {
  it('maps the consumed lap fields', () => {
    const dto: ActivityLapDto = {
      id: activityUuid(2),
      activity_id: ACTIVITY_ID,
      start_time: '2024-05-01T07:00:00',
      total_distance: 1000,
      total_elapsed_time: 300,
      enhanced_avg_pace: 0.3,
      avg_heart_rate: 150,
    }
    expect(mapActivityLap(dto)).toMatchObject({
      id: activityUuid(2),
      totalDistance: 1000,
      totalElapsedTime: 300,
      enhancedAvgPace: 0.3,
      avgHeartRate: 150,
    })
  })
})

describe('fetchActivity', () => {
  it('reads the authenticated endpoint', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(activityDto)
    const activity = await fetchActivity(ACTIVITY_ID)
    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}`)
    expect(activity?.id).toBe(ACTIVITY_ID)
  })

  it('returns null on a 404/422 response', async () => {
    const { HttpError } = await import('@/services/http')
    vi.mocked(apiFetch).mockRejectedValueOnce(
      new HttpError(404, 'Not Found', null, 'urn:endurain:error:not-found'),
    )
    expect(await fetchActivity(ACTIVITY_ID)).toBeNull()
  })

  it('rethrows non-not-found errors', async () => {
    const { HttpError } = await import('@/services/http')
    vi.mocked(apiFetch).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    await expect(fetchActivity(ACTIVITY_ID)).rejects.toBeInstanceOf(HttpError)
  })
})

describe('fetchActivityDetail', () => {
  const lapDto = { id: activityUuid(1), total_distance: 1000 }
  const setDto = { id: activityUuid(2), duration: 30, set_type: 1 }
  const lengthDto = { id: activityUuid(4), number: 1, strokes: 14, swim_stroke: 'freestyle' }
  const climbDto = { id: activityUuid(3), grade: 'V5' }
  const stepDto = { duration_type: 1, message_index: 0 }
  const page = (items: unknown[], next: number | null = null) => ({
    detail_locked: false,
    items,
    total: items.length,
    page: 1,
    num_records: 200,
    next,
  })
  const detailDto = {
    activity: activityDto,
    laps: page([lapDto]),
    sets: page([setDto]),
    lengths: page([lengthDto]),
    climbs: page([climbDto]),
    workout_steps: page([stepDto]),
    legs: page([]),
    owner: null,
    detail_locked: false,
  }

  it('maps the owner the public detail carries, and keeps a hidden one null', async () => {
    const owner = { name: 'Jane Runner', photo_path: null }
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, owner })
    vi.mocked(apiFetch).mockResolvedValueOnce(detailDto)

    const shown = await fetchActivityDetail(ACTIVITY_ID, { authenticated: false })
    const hidden = await fetchActivityDetail(ACTIVITY_ID, { authenticated: false })

    expect(shown?.owner).toEqual({ name: 'Jane Runner', avatarUrl: null })
    expect(hidden?.owner).toBeNull()
  })

  it('maps the format of the original file, and null when there is none', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, original_file_format: 'gpx' })
    vi.mocked(apiFetch).mockResolvedValueOnce(detailDto)

    const withFile = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })
    const withoutFile = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })

    expect(withFile?.originalFileFormat).toBe('gpx')
    expect(withoutFile?.originalFileFormat).toBeNull()
  })

  it('maps whether the detail is locked, with the days only where the response carries them', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      ...detailDto,
      detail_locked: true,
      detail_days: 45,
    })
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, detail_locked: true })

    const own = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })
    const shared = await fetchActivityDetail(ACTIVITY_ID, { authenticated: false })

    expect(own?.detailLock).toMatchObject({ locked: true, days: 45 })
    expect(shared?.detailLock).toMatchObject({ locked: true, days: null })
  })

  it.each([
    ['laps', { laps: true, workout: false, climbs: false }],
    ['lengths', { laps: false, lengths: true, workout: false, climbs: false }],
    ['sets', { laps: false, lengths: false, workout: true, climbs: false }],
    ['workout_steps', { laps: false, workout: true, climbs: false }],
    ['climbs', { laps: false, workout: false, climbs: true }],
    ['best_efforts', { laps: false, workout: false, climbs: false, bestEfforts: true }],
  ])('maps which table is left out when the %s are locked', async (collection, tables) => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      ...detailDto,
      detail_locked: true,
      [collection]: { ...page([]), detail_locked: true },
    })

    const detail = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })

    expect(detail?.detailLock).toMatchObject({ locked: true, ...tables })
  })

  it('reads the activity and its collections in one request', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(detailDto)

    const detail = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })

    expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
      `/activities/${ACTIVITY_ID}/detail`,
      expect.objectContaining({ auth: true }),
    )
    expect(detail?.activity.id).toBe(ACTIVITY_ID)
    expect(detail?.laps).toHaveLength(1)
    expect(detail?.laps?.[0]).toMatchObject({ id: activityUuid(1), totalDistance: 1000 })
    expect(detail?.sets?.[0]).toMatchObject({ id: activityUuid(2), duration: 30 })
    expect(detail?.lengths).toEqual([
      {
        id: activityUuid(4),
        number: 1,
        lapNumber: null,
        duration: null,
        strokes: 14,
        swimStroke: 'freestyle',
      },
    ])
    expect(detail?.climbs?.[0]).toMatchObject({ id: activityUuid(3), grade: 'V5' })
    expect(detail?.workoutSteps?.[0]).toMatchObject({ messageIndex: 0 })
  })

  it('uses the public endpoint when unauthenticated', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(detailDto)

    await fetchActivityDetail(ACTIVITY_ID, { authenticated: false })

    expect(apiFetch).toHaveBeenCalledWith(
      `/public/activities/${ACTIVITY_ID}/detail`,
      expect.objectContaining({ auth: false }),
    )
  })

  it('reports a collection with more pages as incomplete, to be read in full separately', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, laps: page([lapDto], 2) })

    const detail = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })

    expect(detail?.laps).toBeNull()
    expect(detail?.sets).toHaveLength(1)
  })

  it('maps the legs the detail carries, and reports an incomplete page as null', async () => {
    const legDto = { ...activityDto, id: activityUuid(8), parent_activity_id: ACTIVITY_ID }
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, legs: page([legDto]) })
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, legs: page([legDto], 2) })

    const complete = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })
    const incomplete = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })

    expect(complete?.legs).toHaveLength(1)
    expect(complete?.legs?.[0]).toMatchObject({
      id: activityUuid(8),
      parentActivityId: ACTIVITY_ID,
    })
    expect(incomplete?.legs).toBeNull()
  })

  it('maps the best efforts the signed-in detail carries, and none from the public one', async () => {
    const best_efforts = page([makeActivityBestEffortDto()])
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...detailDto, best_efforts })
    vi.mocked(apiFetch).mockResolvedValueOnce({
      ...detailDto,
      best_efforts: page([makeActivityBestEffortDto()], 2),
    })
    vi.mocked(apiFetch).mockResolvedValueOnce(detailDto)

    const own = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })
    const incomplete = await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })
    const shared = await fetchActivityDetail(ACTIVITY_ID, { authenticated: false })

    expect(own?.bestEfforts?.[0]).toMatchObject({ recordType: 'run_5k', elapsedSeconds: 1200 })
    expect(incomplete?.bestEfforts).toBeNull()
    expect(shared?.bestEfforts).toBeNull()
    expect(shared?.detailLock.bestEfforts).toBe(false)
  })

  it('returns null on a 404/422 response', async () => {
    const { HttpError } = await import('@/services/http')
    vi.mocked(apiFetch).mockRejectedValueOnce(
      new HttpError(404, 'Not Found', null, 'urn:endurain:error:not-found'),
    )
    expect(await fetchActivityDetail(ACTIVITY_ID, { authenticated: true })).toBeNull()
  })

  it('rethrows non-not-found errors', async () => {
    const { HttpError } = await import('@/services/http')
    vi.mocked(apiFetch).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    await expect(fetchActivityDetail(ACTIVITY_ID, { authenticated: true })).rejects.toBeInstanceOf(
      HttpError,
    )
  })
})

describe('week activities query key', () => {
  it('differs by first day of the week, so a changed setting refetches', () => {
    expect(queryKeys.activities.weekActivities(userUuid(7), 1, 'monday')).not.toEqual(
      queryKeys.activities.weekActivities(userUuid(7), 1, 'sunday'),
    )
  })
})

describe('fetchUserWeekActivities', () => {
  it('requests the user week endpoint and maps the results', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [activityDto],
      total: 1,
      page: 1,
      num_records: 200,
      next: null,
    })
    const result = await fetchUserWeekActivities(userUuid(7), 3, 'monday', 1)
    expect(apiFetch).toHaveBeenCalledWith(
      expect.stringMatching(
        new RegExp(
          `^/users/${userUuid(7)}/activities\\?start_date=\\d{4}-\\d{2}-\\d{2}&end_date=\\d{4}-\\d{2}-\\d{2}&page_number=1&num_records=200$`,
        ),
      ),
      expect.objectContaining({ signal: undefined }),
    )
    expect(result.items).toHaveLength(1)
    expect(result.items[0]?.id).toBe(ACTIVITY_ID)
    expect(result.nextPage).toBeNull()
  })

  it('asks for a further page by its number and names the one after it', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [activityDto],
      total: 601,
      page: 2,
      num_records: 200,
      next: 3,
    })
    const result = await fetchUserWeekActivities(userUuid(7), 51, 'monday', 2)
    const url = vi.mocked(apiFetch).mock.calls[0]?.[0] as string
    expect(new URLSearchParams(url.split('?')[1]).get('page_number')).toBe('2')
    expect(result.nextPage).toBe(3)
  })

  describe('with a fixed date', () => {
    beforeEach(() => {
      vi.useFakeTimers()
      // A Wednesday.
      vi.setSystemTime(new Date(2026, 10, 4, 12))
      vi.mocked(apiFetch).mockResolvedValue({ items: [] })
    })
    afterEach(() => {
      vi.useRealTimers()
    })

    const requestedParams = (): URLSearchParams => {
      const url = vi.mocked(apiFetch).mock.calls[0]?.[0] as string
      return new URLSearchParams(url.split('?')[1])
    }

    it("starts the week on the viewer's first day of the week", async () => {
      await fetchUserWeekActivities(userUuid(7), 0, 'sunday', 1)
      expect(requestedParams().get('start_date')).toBe('2026-11-01')
      expect(requestedParams().get('end_date')).toBe('2026-11-07')
    })

    it('leaves the oldest bucket open-ended, ending before week 50 starts', async () => {
      await fetchUserWeekActivities(userUuid(7), 51, 'monday', 1)
      // Week 50 starts 2025-11-17 (a Monday), so the bucket ends the day before.
      expect(requestedParams().has('start_date')).toBe(false)
      expect(requestedParams().get('end_date')).toBe('2025-11-16')
    })
  })

  it('treats an empty page as no activities', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      num_records: 200,
      next: null,
    })
    await expect(fetchUserWeekActivities(userUuid(7), 0, 'monday', 1)).resolves.toEqual({
      items: [],
      nextPage: null,
    })
  })
})

describe('fetchActivityStreams', () => {
  it('makes one request per endpoint, carrying max_points', async () => {
    vi.mocked(apiFetch).mockResolvedValue(SAMPLES_DTO)
    await fetchActivityStreams(ACTIVITY_ID, { authenticated: true })
    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(apiFetch).toHaveBeenLastCalledWith(
      `/activities/${ACTIVITY_ID}/streams?max_points=2000`,
      expect.objectContaining({ auth: true }),
    )
    await fetchActivityStreams(ACTIVITY_ID, { authenticated: false })
    expect(apiFetch).toHaveBeenCalledTimes(2)
    expect(apiFetch).toHaveBeenLastCalledWith(
      `/public/activities/${ACTIVITY_ID}/streams?max_points=2000`,
      expect.objectContaining({ auth: false }),
    )
  })

  it('maps the response to the domain model', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(SAMPLES_DTO)
    expect(await fetchActivityStreams(ACTIVITY_ID, { authenticated: true })).toEqual(
      mapActivityStreams(SAMPLES_DTO),
    )
  })

  it('returns null on a not-found problem', async () => {
    const { HttpError } = await import('@/services/http')
    vi.mocked(apiFetch).mockRejectedValueOnce(
      new HttpError(404, 'Not Found', null, 'urn:endurain:error:not-found'),
    )
    expect(await fetchActivityStreams(ACTIVITY_ID, { authenticated: true })).toBeNull()
  })

  it('rethrows other errors', async () => {
    const { HttpError } = await import('@/services/http')
    vi.mocked(apiFetch).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    await expect(fetchActivityStreams(ACTIVITY_ID, { authenticated: true })).rejects.toBeInstanceOf(
      HttpError,
    )
  })
})

describe('fetchActivityLaps', () => {
  it('requests the authenticated and public lap endpoints', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ items: [], next: null })
    await fetchActivityLaps(ACTIVITY_ID, { authenticated: true })
    expect(apiFetch).toHaveBeenCalledWith(
      `/activities/${ACTIVITY_ID}/laps?num_records=200&page_number=1`,
      expect.objectContaining({ auth: true }),
    )
    await fetchActivityLaps(ACTIVITY_ID, { authenticated: false })
    expect(apiFetch).toHaveBeenCalledWith(
      `/public/activities/${ACTIVITY_ID}/laps?num_records=200&page_number=1`,
      expect.objectContaining({ auth: false }),
    )
  })

  it('walks every page the server advertises', async () => {
    // The read is paginated server-side; showing only page 1 would silently
    // drop laps from a long activity.
    const lap = {
      id: activityUuid(1),
      activity_id: ACTIVITY_ID,
      start_time: '2024-01-15T08:00:00Z',
    }
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({ items: [lap], next: 2 })
      .mockResolvedValueOnce({ items: [{ ...lap, id: activityUuid(2) }], next: null })

    const laps = await fetchActivityLaps(ACTIVITY_ID, { authenticated: true })

    expect(laps).toHaveLength(2)
    expect(apiFetch).toHaveBeenLastCalledWith(
      `/activities/${ACTIVITY_ID}/laps?num_records=200&page_number=2`,
      expect.objectContaining({ auth: true }),
    )
  })
})

describe('fetchActivityLegs', () => {
  const legDto = { ...activityDto, id: activityUuid(8), parent_activity_id: ACTIVITY_ID }

  it('requests the authenticated and public legs endpoints', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ items: [], next: null })
    await fetchActivityLegs(ACTIVITY_ID, { authenticated: true })
    expect(apiFetch).toHaveBeenCalledWith(
      `/activities/${ACTIVITY_ID}/legs?num_records=200&page_number=1`,
      expect.objectContaining({ auth: true }),
    )
    await fetchActivityLegs(ACTIVITY_ID, { authenticated: false })
    expect(apiFetch).toHaveBeenCalledWith(
      `/public/activities/${ACTIVITY_ID}/legs?num_records=200&page_number=1`,
      expect.objectContaining({ auth: false }),
    )
  })

  it('maps every leg through the summary mapper, following the pages', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({ items: [legDto], next: 2 })
      .mockResolvedValueOnce({ items: [{ ...legDto, id: activityUuid(9) }], next: null })

    const legs = await fetchActivityLegs(ACTIVITY_ID, { authenticated: true })

    expect(legs.map((leg) => leg.id)).toEqual([activityUuid(8), activityUuid(9)])
    expect(legs[0]).toMatchObject({ parentActivityId: ACTIVITY_ID })
    expect(legs[0]).not.toHaveProperty('privateNotes')
  })
})

describe('setActivityGear', () => {
  it('sends the gear ids alone and maps the result', async () => {
    const gearIds = ['00000000-0000-4000-8000-000000000042', '00000000-0000-4000-8000-000000000043']
    const activity = mapActivity(activityDto)
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...activityDto, gear_ids: gearIds })

    const updated = await setActivityGear(activity, gearIds)

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}`, {
      method: 'PATCH',
      body: JSON.stringify({ gear_ids: gearIds }),
      headers: { 'If-Match': '"3"' },
    })
    expect(updated.gearIds).toEqual(gearIds)
  })

  it('clears every association with an empty list', async () => {
    const activity = mapActivity(activityDto)
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...activityDto, gear_ids: [] })

    const updated = await setActivityGear(activity, [])

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}`, {
      method: 'PATCH',
      body: JSON.stringify({ gear_ids: [] }),
      headers: { 'If-Match': '"3"' },
    })
    expect(updated.gearIds).toEqual([])
  })

  it('sends a version no stored row has when the copy carries none, so the backend refuses it', async () => {
    const activity = mapActivity({ ...activityDto, version: null })
    vi.mocked(apiFetch).mockResolvedValueOnce(activityDto)

    await setActivityGear(activity, ['00000000-0000-4000-8000-000000000042'])

    expect(vi.mocked(apiFetch).mock.lastCall?.[1]?.headers).toEqual({ 'If-Match': '"0"' })
  })
})

describe('trimActivity', () => {
  it('sends the window as bounds and maps the recomputed activity back', async () => {
    const activity = mapActivity(activityDto)
    vi.mocked(apiFetch).mockResolvedValueOnce({
      ...activityDto,
      distance: 4000,
      trim_start_ms: 60_000,
      trim_end_ms: 300_000,
    })

    const trimmed = await trimActivity(activity, { startMs: 60_000, endMs: 300_000 })

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}/trim`, {
      method: 'POST',
      body: JSON.stringify({ trim_start_ms: 60_000, trim_end_ms: 300_000 }),
      headers: { 'If-Match': '"3"' },
    })
    expect(trimmed).toMatchObject({ distance: 4000, trimStartMs: 60_000, trimEndMs: 300_000 })
  })

  it('sends an empty window to hand back the whole recording', async () => {
    const activity = mapActivity({ ...activityDto, trim_start_ms: 60_000, trim_end_ms: 300_000 })
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...activityDto, trim_start_ms: null })

    const restored = await trimActivity(activity, null)

    expect(vi.mocked(apiFetch).mock.lastCall?.[1]?.body).toEqual(
      JSON.stringify({ trim_start_ms: null, trim_end_ms: null }),
    )
    expect(restored.trimStartMs).toBeNull()
    expect(restored.trimEndMs).toBeNull()
  })
})

describe('deleteActivity', () => {
  it('sends a DELETE to the activity delete endpoint', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ detail: 'deleted' })

    await deleteActivity(ACTIVITY_ID, 3)

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}`, {
      method: 'DELETE',
      headers: { 'If-Match': '"3"' },
    })
  })
})

describe('updateUserActivitiesVisibility', () => {
  const bulkEdit = (status: string) => ({
    id: '00000000-0000-4000-8000-0000000000a1',
    kind: 'activities_bulk_edit',
    status,
    created_at: '2026-01-01T00:00:00Z',
  })

  it('patches the collection with the requested visibility', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(bulkEdit('queued'))
      .mockResolvedValueOnce(bulkEdit('succeeded'))

    await updateUserActivitiesVisibility('followers')

    expect(apiFetch).toHaveBeenCalledWith('/activities', {
      method: 'PATCH',
      body: JSON.stringify({ visibility: 'followers' }),
    })
  })

  it('follows the queued edit job until it completes', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(apiFetch)
        .mockResolvedValueOnce(bulkEdit('queued'))
        .mockResolvedValueOnce(bulkEdit('running'))
        .mockResolvedValueOnce(bulkEdit('succeeded'))

      const done = updateUserActivitiesVisibility('private')
      await vi.advanceTimersByTimeAsync(2_000)
      await vi.advanceTimersByTimeAsync(2_000)
      await done

      expect(apiFetch).toHaveBeenNthCalledWith(2, '/jobs/00000000-0000-4000-8000-0000000000a1', {
        signal: undefined,
      })
      expect(apiFetch).toHaveBeenCalledTimes(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('reports an edit that failed on the server', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(bulkEdit('queued'))
      .mockResolvedValueOnce(bulkEdit('failed'))

    await expect(updateUserActivitiesVisibility('private')).rejects.toThrow(/failed/)
  })
})

describe('editActivity', () => {
  it('sends the full edit payload, clears empty text fields, and maps the result', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      ...activityDto,
      name: 'Evening run',
      visibility: 'private',
    })

    const updated = await editActivity(
      ACTIVITY_ID,
      {
        name: 'Evening run',
        activityType: 'run',
        description: '',
        privateNotes: 'note',
        visibility: 'private',
        isHidden: true,
        excludedFromThresholds: true,
        hideStartTime: false,
        hideLocation: false,
        hideMap: true,
        hideHr: false,
        hidePower: false,
        hideCadence: false,
        hideElevation: false,
        hideSpeed: false,
        hidePace: false,
        hideLaps: false,
        hideWorkoutSetsSteps: false,
        hideGear: false,
        hidePhotos: false,
        hideCalories: true,
      },
      3,
    )

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}`, {
      method: 'PATCH',
      headers: { 'If-Match': '"3"' },
      body: JSON.stringify({
        name: 'Evening run',
        activity_type: 'run',
        description: null,
        private_notes: 'note',
        visibility: 'private',
        is_hidden: true,
        excluded_from_thresholds: true,
        hide_start_time: false,
        hide_location: false,
        hide_map: true,
        hide_hr: false,
        hide_power: false,
        hide_cadence: false,
        hide_elevation: false,
        hide_speed: false,
        hide_pace: false,
        hide_laps: false,
        hide_workout_sets_steps: false,
        hide_gear: false,
        hide_photos: false,
        hide_calories: true,
      }),
    })
    expect(updated.name).toBe('Evening run')
  })

  it('sends a rating as a number, null to clear it, and leaves it out when undefined', async () => {
    vi.mocked(apiFetch).mockResolvedValue(activityDto)
    const base = { name: 'Run', description: 'd', privateNotes: '' }

    await editActivity(ACTIVITY_ID, { ...base, workoutRpe: 60, workoutFeeling: null }, 3)
    await editActivity(ACTIVITY_ID, { ...base, workoutRpe: undefined }, 3)

    const bodies = vi.mocked(apiFetch).mock.calls.map(([, init]) => JSON.parse(String(init?.body)))
    expect(bodies[0]).toMatchObject({ workout_rpe: 60, workout_feeling: null })
    expect(bodies[1]).not.toHaveProperty('workout_rpe')
    expect(bodies[1]).not.toHaveProperty('workout_feeling')
  })

  it('leaves out the type and the privacy fields an edit does not carry', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(activityDto)

    await editActivity(ACTIVITY_ID, { name: 'Run', description: 'd', privateNotes: '' }, 3)

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ACTIVITY_ID}`, {
      method: 'PATCH',
      headers: { 'If-Match': '"3"' },
      body: JSON.stringify({ name: 'Run', description: 'd', private_notes: null }),
    })
  })
})

describe('fetchUserActivitiesPage', () => {
  it('builds the list URL from the filters and reads the total from the envelope', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [activityDto],
      total: 42,
      page: 2,
      num_records: 25,
      next: 3,
    })

    const result = await fetchUserActivitiesPage({
      userId: userUuid(7),
      page: 2,
      numRecords: 25,
      filters: {
        types: ['run', 'trail_run'],
        startDate: '2024-01-01',
        endDate: '2024-12-31',
        nameSearch: ' run ',
      },
      sortBy: 'distance',
      sortOrder: 'asc',
    })

    // One request, not two: the total now travels with the page, so the filters
    // cannot drift between a list call and a separate count call.
    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(apiFetch).toHaveBeenCalledWith(
      '/activities?type=run&type=trail_run&start_date=2024-01-01&end_date=2024-12-31&name_contains=run&sort_by=distance&sort_order=asc&page_number=2&num_records=25',
      expect.objectContaining({ signal: undefined }),
    )
    expect(result.total).toBe(42)
    expect(result.records).toHaveLength(1)
    expect(result.records[0]?.id).toBe(ACTIVITY_ID)
  })

  it('omits empty filters from the list URL', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      num_records: 10,
      next: null,
    })

    const result = await fetchUserActivitiesPage({
      userId: userUuid(3),
      page: 1,
      numRecords: 10,
      filters: { types: [], startDate: null, endDate: null, nameSearch: null },
      sortBy: 'start_time',
      sortOrder: 'desc',
    })

    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(apiFetch).toHaveBeenCalledWith(
      '/activities?sort_by=start_time&sort_order=desc&page_number=1&num_records=10',
      expect.objectContaining({ signal: undefined }),
    )
    expect(result).toEqual({ records: [], total: 0 })
  })

  it('treats no types as no type filter', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      num_records: 25,
      next: null,
    })

    await fetchUserActivitiesPage({
      userId: userUuid(1),
      page: 1,
      numRecords: 25,
      filters: { types: [], startDate: null, endDate: null, nameSearch: null },
      sortBy: 'name',
      sortOrder: 'asc',
    })

    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      '/activities?sort_by=name&sort_order=asc&page_number=1&num_records=25',
      expect.objectContaining({ signal: undefined }),
    )
  })
})

describe('fetchFollowersActivities', () => {
  const feedPage = {
    items: [
      { ...activityDto, id: activityUuid(1), user_id: userUuid(7) },
      { ...activityDto, id: activityUuid(2), user_id: userUuid(8) },
      { ...activityDto, id: activityUuid(3), user_id: userUuid(7) },
    ],
    num_records: 25,
    next_cursor: 'cursor-2',
    users: {
      [userUuid(7)]: {
        id: userUuid(7),
        name: 'Jane Runner',
        username: 'jane',
        city: null,
        photo_path: null,
      },
    },
  }

  it('requests the feed with the cursor and maps the slice', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(feedPage)

    const slice = await fetchFollowersActivities('cursor-1', 25, 'following')

    expect(apiFetch).toHaveBeenCalledWith(
      '/activities/feed?num_records=25&scope=following&cursor=cursor-1',
      {
        signal: undefined,
      },
    )
    expect(slice.items.map((activity) => activity.id)).toEqual([
      activityUuid(1),
      activityUuid(2),
      activityUuid(3),
    ])
    expect(slice.nextCursor).toBe('cursor-2')
  })

  it("asks for the viewer's own activities with scope=mine", async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(feedPage)

    await fetchFollowersActivities(null, 25, 'mine')

    expect(apiFetch).toHaveBeenCalledWith('/activities/feed?num_records=25&scope=mine', {
      signal: undefined,
    })
  })

  it('returns each distinct owner once, from the same response', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(feedPage)

    const { owners } = await fetchFollowersActivities(null, 25, 'following')

    expect(apiFetch).toHaveBeenCalledOnce()
    expect([...owners.keys()].sort()).toEqual([userUuid(7), userUuid(8)].sort())
    expect(owners.get(userUuid(7))).toMatchObject({ name: 'Jane Runner' })
    // 8 is inactive or awaiting approval, so the server left it out: same as a 404 lookup.
    expect(owners.get(userUuid(8))).toBeNull()
  })

  it('returns no owners for an empty slice', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ items: [], num_records: 25, next_cursor: null })

    const slice = await fetchFollowersActivities(null, 25, 'following')

    expect(slice).toEqual({ items: [], nextCursor: null, owners: new Map() })
  })
})

describe('fetchUserActivityTypes', () => {
  it('returns the keys of the response, dropping any the client does not know', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ ride: 'Ride', run: 'Run', curling: 'Curling' })

    await expect(fetchUserActivityTypes()).resolves.toEqual(['ride', 'run'])

    expect(apiFetch).toHaveBeenCalledWith(
      '/activities/types',
      expect.objectContaining({ signal: undefined }),
    )
  })

  it('returns no types when the body is null', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(null)
    await expect(fetchUserActivityTypes()).resolves.toEqual([])
  })
})

describe('local-calendar period anchoring', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('sends the viewer local date so the backend resolves the right week/month', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({})
    await fetchActivityStats(userUuid(7), 'week')

    const url = vi.mocked(apiFetch).mock.calls[0]?.[0] as string
    const sentDate = new URLSearchParams(url.split('?')[1]).get('date')
    const now = new Date()
    const localToday = [
      now.getFullYear(),
      String(now.getMonth() + 1).padStart(2, '0'),
      String(now.getDate()).padStart(2, '0'),
    ].join('-')

    expect(sentDate).toBe(localToday)
  })

  it('derives the week range from the local calendar, not UTC', async () => {
    // 2026-01-05T13:30:00Z is Monday the 5th in UTC but already Tuesday the 6th
    // for a viewer at UTC+13 — either way the range must start on a Monday and
    // span exactly seven days in the viewer's own calendar.
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date('2026-01-05T13:30:00Z'))
      vi.mocked(apiFetch).mockResolvedValueOnce([])
      await fetchUserWeekActivities(userUuid(7), 0, 'monday', 1)

      const url = vi.mocked(apiFetch).mock.calls[0]?.[0] as string
      const params = new URLSearchParams(url.split('?')[1])
      const start = params.get('start_date') as string
      const end = params.get('end_date') as string

      const [sy, sm, sd] = start.split('-').map(Number)
      const startLocal = new Date(sy as number, (sm as number) - 1, sd as number)
      expect(startLocal.getDay()).toBe(1) // Monday in the viewer's calendar

      const [ey, em, ed] = end.split('-').map(Number)
      const endLocal = new Date(ey as number, (em as number) - 1, ed as number)
      expect((endLocal.getTime() - startLocal.getTime()) / 86_400_000).toBe(6)

      // The anchor day itself must fall inside the returned week.
      const now = new Date()
      const todayLocal = new Date(now.getFullYear(), now.getMonth(), now.getDate())
      expect(todayLocal.getTime()).toBeGreaterThanOrEqual(startLocal.getTime())
      expect(todayLocal.getTime()).toBeLessThanOrEqual(endLocal.getTime())
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('conditional activity writes', () => {
  it('editActivity sends If-Match built from the version the form was loaded at', async () => {
    // Without this header the save is last-writer-wins: the edit form posts
    // every field it holds, so a copy loaded before someone else's change
    // silently reverts that change.
    vi.mocked(apiFetch).mockResolvedValueOnce(activityDto)

    await editActivity(
      ACTIVITY_ID,
      {
        name: 'Evening run',
        activityType: 'run',
        description: '',
        privateNotes: '',
        visibility: 'public',
        isHidden: false,
        hideStartTime: false,
        hideLocation: false,
        hideMap: false,
        hideHr: false,
        hidePower: false,
        hideCadence: false,
        hideElevation: false,
        hideSpeed: false,
        hidePace: false,
        hideLaps: false,
        hideWorkoutSetsSteps: false,
        hideGear: false,
        hidePhotos: false,
        hideCalories: false,
      },
      7,
    )

    expect(vi.mocked(apiFetch).mock.lastCall?.[1]?.headers).toEqual({ 'If-Match': '"7"' })
  })

  it('maps the version off the wire so it can be echoed back', async () => {
    expect(mapActivity({ ...activityDto, version: 9 }).version).toBe(9)
  })
})

describe('activity file downloads', () => {
  it('downloads the original file as a blob, with no timeout', async () => {
    const blob = new Blob(['fit'])
    vi.mocked(apiFetch).mockResolvedValueOnce(blob)

    await expect(downloadActivityFile(ACTIVITY_ID)).resolves.toBe(blob)

    expect(apiFetch).toHaveBeenCalledExactlyOnceWith(`/activities/${ACTIVITY_ID}/file`, {
      responseType: 'blob',
      timeoutMs: 0,
      signal: undefined,
    })
  })

  it('downloads the activity written as the asked format', async () => {
    const blob = new Blob(['<gpx/>'])
    vi.mocked(apiFetch).mockResolvedValueOnce(blob)

    await expect(exportActivityFile(ACTIVITY_ID, 'gpx')).resolves.toBe(blob)

    expect(apiFetch).toHaveBeenCalledExactlyOnceWith(
      `/activities/${ACTIVITY_ID}/export?format=gpx`,
      { responseType: 'blob', timeoutMs: 0, signal: undefined },
    )
  })
})

describe('refetchActivityFileFromGarmin', () => {
  const refetch = (status: string) => ({
    id: '00000000-0000-4000-8000-0000000000b1',
    kind: 'garmin_sync_activity_file',
    status,
    created_at: '2026-01-01T00:00:00Z',
  })

  it('queues the refetch, follows its job, then reads the activity again', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(refetch('queued'))
      .mockResolvedValueOnce(refetch('succeeded'))
      .mockResolvedValueOnce({ ...activityDto, parent_activity_id: activityUuid(9) })

    const activity = await refetchActivityFileFromGarmin(ACTIVITY_ID)

    expect(apiFetch).toHaveBeenNthCalledWith(1, `/garmin/activities/${ACTIVITY_ID}/refetch-file`, {
      method: 'POST',
    })
    expect(apiFetch).toHaveBeenNthCalledWith(2, '/jobs/00000000-0000-4000-8000-0000000000b1', {
      signal: undefined,
    })
    expect(apiFetch).toHaveBeenNthCalledWith(3, `/activities/${ACTIVITY_ID}`)
    expect(activity?.parentActivityId).toBe(activityUuid(9))
  })

  it('reports a refetch that failed on the server, without reading the activity', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(refetch('queued'))
      .mockResolvedValueOnce(refetch('failed'))

    await expect(refetchActivityFileFromGarmin(ACTIVITY_ID)).rejects.toThrow(/failed/)
    expect(apiFetch).toHaveBeenCalledTimes(2)
  })
})

describe('createManualActivity', () => {
  const input = {
    name: 'Pool swim',
    activityType: 'lap_swimming',
    startTime: '2026-06-01T07:30:00+01:00',
    timezone: 'Europe/Lisbon',
    durationSeconds: 2700,
    distance: 1500,
    elevationGain: null,
    calories: null,
    workoutRpe: null,
    workoutFeeling: null,
    description: '',
    privateNotes: '   ',
    visibility: null,
    gearIds: null,
  } as const

  it('posts the entry as an idempotent request, leaving out what was left empty', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      ...activityDto,
      sources: [{ kind: 'manual', channel: 'manual', received_at: '2026-06-01T08:00:00Z' }],
    })

    const created = await createManualActivity(input)

    expect(apiFetch).toHaveBeenCalledWith('/activities', {
      method: 'POST',
      idempotent: true,
      body: JSON.stringify({
        name: 'Pool swim',
        activity_type: 'lap_swimming',
        start_time: '2026-06-01T07:30:00+01:00',
        timezone: 'Europe/Lisbon',
        duration_seconds: 2700,
        distance: 1500,
      }),
    })
    expect(created.id).toBe(ACTIVITY_ID)
    expect(created.sourceKinds).toEqual(['manual'])
  })

  it('sends every value the athlete entered, `[]` for no gear included', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(activityDto)

    await createManualActivity({
      ...input,
      elevationGain: 12,
      calories: 400,
      workoutRpe: 60,
      workoutFeeling: 0,
      description: 'Easy',
      privateNotes: 'Sore shoulder',
      visibility: 'private',
      gearIds: [],
    })

    const [, init] = vi.mocked(apiFetch).mock.calls[0] as [string, { body: string }]
    expect(JSON.parse(init.body)).toEqual({
      name: 'Pool swim',
      activity_type: 'lap_swimming',
      start_time: '2026-06-01T07:30:00+01:00',
      timezone: 'Europe/Lisbon',
      duration_seconds: 2700,
      distance: 1500,
      elevation_gain: 12,
      calories: 400,
      workout_rpe: 60,
      workout_feeling: 0,
      description: 'Easy',
      private_notes: 'Sore shoulder',
      visibility: 'private',
      gear_ids: [],
    })
  })

  it('maps no sources to an empty list', async () => {
    expect(mapActivity(activityDto).sourceKinds).toEqual([])
  })
})
