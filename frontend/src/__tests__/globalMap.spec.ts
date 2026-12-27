import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'

import type { LineString } from 'geojson'

import type { GeoPoint, MapOverviewTrack } from '@/composables/useMapProvider'
import type { ActivityTrack, ActivityTrackDto, Outing } from '@/features/activities/types'

import { apiFetch, HttpError } from '@/services/http'
import { useGlobalMap } from '@/features/activities/composables/useGlobalMap'
import {
  fetchActivityTrackSlice,
  mapActivityTrack,
} from '@/features/activities/services/activities'
import { findJourneys } from '@/features/activities/utils/journeys'
import {
  nearestNonEmpty,
  overlapsPeriod,
  periodCounts,
  periodOf,
  periodsBetween,
} from '@/features/activities/utils/mapPeriods'
import { decodePolyline } from '@/features/activities/utils/polyline'
import { clusterPoints, mountMapLibreOverview } from '@/providers/mapLibreOverviewMap'
import { activityUuid } from './fixtures/activity'
import { maps } from './fixtures/maplibre'

vi.mock('maplibre-gl', async (importOriginal) => {
  const { FakeMap, FakeMarker } = await import('./fixtures/maplibre')
  return {
    ...(await importOriginal<typeof import('maplibre-gl')>()),
    Map: FakeMap,
    Marker: FakeMarker,
  }
})

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

afterEach(() => {
  vi.mocked(apiFetch).mockReset()
})

/** Roughly 1 km of latitude. */
const KM = 0.009

const HOME: GeoPoint = { lat: 45, lng: 6 }
const WORK: GeoPoint = { lat: 45 + 10 * KM, lng: 6 }

let nextId = 1

/** A track from `from` to `to`, with a midpoint off the straight line so it is never a loop by accident. */
function track(from: GeoPoint, to: GeoPoint, start: string, end: string): ActivityTrack {
  return {
    activityId: activityUuid(nextId++),
    activityType: 'hike',
    name: 'Hike',
    distance: 20_000,
    totalTimerTime: 32_400,
    startTime: start,
    endTime: end,
    startDate: start.slice(0, 10),
    endDate: end.slice(0, 10),
    lines: [
      {
        activityType: 'hike',
        points: [from, { lat: (from.lat + to.lat) / 2, lng: from.lng + 5 * KM }, to],
      },
    ],
    legTypes: [],
    detailLocked: false,
  }
}

/** The ids of an outing's activities, in order. */
function idsOf(outing: Outing): string[] {
  return outing.activities.map((activity) => activity.activityId)
}

/** A point `km` north of home. */
function north(km: number): GeoPoint {
  return { lat: HOME.lat + km * KM, lng: HOME.lng }
}

/** A triathlon from `from` to `to`: a swim, a ride and a run, back to back, each a line of its own sport. */
function triathlon(from: GeoPoint, to: GeoPoint, start: string, end: string): ActivityTrack {
  const at = (share: number): GeoPoint => ({
    lat: from.lat + (to.lat - from.lat) * share,
    lng: from.lng + (to.lng - from.lng) * share,
  })
  return {
    ...track(from, to, start, end),
    activityType: 'multisport',
    lines: [
      { activityType: 'open_water_swimming', points: [at(0), at(0.1)] },
      { activityType: 'ride', points: [at(0.1), at(0.8)] },
      { activityType: 'run', points: [at(0.8), at(1)] },
    ],
    legTypes: ['open_water_swimming', 'ride', 'run'],
  }
}

describe('decodePolyline', () => {
  it('decodes the worked example of the encoded polyline format', () => {
    expect(decodePolyline('_p~iF~ps|U_ulLnnqC_mqNvxq`@')).toEqual([
      { lat: 38.5, lng: -120.2 },
      { lat: 40.7, lng: -120.95 },
      { lat: 43.252, lng: -126.453 },
    ])
  })

  it('decodes an empty track to no points', () => {
    expect(decodePolyline('')).toEqual([])
  })
})

describe('fetchActivityTrackSlice', () => {
  const dto: ActivityTrackDto = {
    activity_id: activityUuid(1),
    activity_type: 'run',
    name: 'Morning run',
    distance: 10_000,
    total_timer_time: 3_600,
    started_at: '2026-07-01T07:00:00Z',
    ended_at: '2026-07-01T08:00:00Z',
    start_date: '2026-07-01',
    end_date: '2026-07-01',
    track: '_p~iF~ps|U_ulLnnqC',
    detail_locked: false,
    legs: [],
  }

  /** The 429 the default rate limit answers with, naming the seconds to wait. */
  function throttled(retryAfterSeconds: number): HttpError {
    return new HttpError(
      429,
      'Too Many Requests',
      null,
      'urn:endurain:error:too-many-requests',
      null,
      [],
      retryAfterSeconds,
    )
  }

  afterEach(() => {
    vi.useRealTimers()
  })

  it('reads the first slice at the largest size and decodes each track', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [dto],
      num_records: 200,
      next_cursor: 'next',
      detail_days: 30,
    })

    const slice = await fetchActivityTrackSlice(null)

    expect(apiFetch).toHaveBeenCalledWith('/activities/tracks?num_records=200', {
      signal: undefined,
    })
    expect(slice.nextCursor).toBe('next')
    expect(slice.detailDays).toBe(30)
    expect(slice.tracks).toEqual([mapActivityTrack(dto)])
    expect(slice.tracks[0]).toMatchObject({
      name: 'Morning run',
      distance: 10_000,
      totalTimerTime: 3_600,
      lines: [
        {
          activityType: 'run',
          points: [
            { lat: 38.5, lng: -120.2 },
            { lat: 40.7, lng: -120.95 },
          ],
        },
      ],
    })
  })

  it('reads the slice a cursor names, the last one leading nowhere', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [],
      num_records: 200,
      next_cursor: null,
      detail_days: null,
    })

    const slice = await fetchActivityTrackSlice('first')

    expect(vi.mocked(apiFetch).mock.calls.map(([path]) => path)).toEqual([
      '/activities/tracks?num_records=200&cursor=first',
    ])
    expect(slice).toEqual({ tracks: [], nextCursor: null, detailDays: null })
  })

  it('keeps an activity whose route is not served, with no line to draw', () => {
    expect(mapActivityTrack({ ...dto, track: null, detail_locked: true })).toMatchObject({
      name: 'Morning run',
      distance: 10_000,
      lines: [],
      detailLocked: true,
    })
  })

  it("decodes each leg's track of a multisport activity into a line in its sport, and keeps every leg's type", () => {
    const multisport: ActivityTrackDto = {
      ...dto,
      activity_type: 'multisport',
      track: null,
      legs: [
        { activity_type: 'open_water_swimming', track: '_p~iF~ps|U' },
        { activity_type: 'transition', track: null },
        { activity_type: 'ride', track: '_p~iF~ps|U_ulLnnqC' },
      ],
    }

    expect(mapActivityTrack(multisport)).toMatchObject({
      activityType: 'multisport',
      legTypes: ['open_water_swimming', 'transition', 'ride'],
      lines: [
        { activityType: 'open_water_swimming', points: [{ lat: 38.5, lng: -120.2 }] },
        {
          activityType: 'ride',
          points: [
            { lat: 38.5, lng: -120.2 },
            { lat: 40.7, lng: -120.95 },
          ],
        },
      ],
    })
  })

  it('asks for a throttled slice again once its wait is over', async () => {
    vi.useFakeTimers()
    vi.mocked(apiFetch)
      .mockRejectedValueOnce(throttled(30))
      .mockResolvedValueOnce({ items: [dto], num_records: 200, next_cursor: null })

    const loading = fetchActivityTrackSlice('first')
    await vi.advanceTimersByTimeAsync(29_999)
    expect(apiFetch).toHaveBeenCalledOnce()
    await vi.advanceTimersByTimeAsync(1)
    const slice = await loading

    expect(slice.tracks.map((t) => t.activityId)).toEqual([activityUuid(1)])
    expect(vi.mocked(apiFetch).mock.calls.map(([path]) => path)).toEqual([
      '/activities/tracks?num_records=200&cursor=first',
      '/activities/tracks?num_records=200&cursor=first',
    ])
  })

  it('stops waiting for a throttled slice as soon as the load is aborted', async () => {
    vi.useFakeTimers()
    vi.mocked(apiFetch).mockRejectedValueOnce(throttled(30))
    const controller = new AbortController()

    const loading = fetchActivityTrackSlice(null, controller.signal)
    await vi.advanceTimersByTimeAsync(0)
    controller.abort()

    await expect(loading).rejects.toMatchObject({ name: 'AbortError' })
    expect(apiFetch).toHaveBeenCalledOnce()
  })
})

describe('periods', () => {
  it('finds the week, month and year holding a date', () => {
    expect(periodOf('2026-07-15', 'week', 'monday')).toEqual({
      startDate: '2026-07-13',
      endDate: '2026-07-19',
    })
    expect(periodOf('2026-07-15', 'week', 'sunday')).toEqual({
      startDate: '2026-07-12',
      endDate: '2026-07-18',
    })
    expect(periodOf('2024-02-10', 'month', 'monday')).toEqual({
      startDate: '2024-02-01',
      endDate: '2024-02-29',
    })
    expect(periodOf('2026-07-15', 'year', 'monday')).toEqual({
      startDate: '2026-01-01',
      endDate: '2026-12-31',
    })
  })

  it('lists every period between two dates, empty ones included', () => {
    expect(periodsBetween('2025-11-20', '2026-02-03', 'month', 'monday')).toEqual([
      { startDate: '2025-11-01', endDate: '2025-11-30' },
      { startDate: '2025-12-01', endDate: '2025-12-31' },
      { startDate: '2026-01-01', endDate: '2026-01-31' },
      { startDate: '2026-02-01', endDate: '2026-02-28' },
    ])
  })

  it('finds a range in every period it shares a day with', () => {
    const week = { startDate: '2026-07-13', endDate: '2026-07-19' }
    expect(overlapsPeriod(week, { startDate: '2026-07-18', endDate: '2026-07-21' })).toBe(true)
    expect(overlapsPeriod(week, { startDate: '2026-07-10', endDate: '2026-07-13' })).toBe(true)
    expect(overlapsPeriod(week, { startDate: '2026-07-20', endDate: '2026-07-21' })).toBe(false)
  })

  it('counts each date in the period holding it', () => {
    const months = periodsBetween('2026-01-01', '2026-04-30', 'month', 'monday')

    expect(periodCounts(months, ['2026-01-10', '2026-01-31', '2026-04-30'])).toEqual([2, 0, 0, 1])
  })

  it('finds the nearest period with activities on either side, past the empty ones', () => {
    const counts = [1, 0, 0, 2, 0]

    expect(nearestNonEmpty(counts, 3, -1)).toBe(0)
    expect(nearestNonEmpty(counts, 0, 1)).toBe(3)
    expect(nearestNonEmpty(counts, 3, 1)).toBeNull()
  })
})

describe('useGlobalMap', () => {
  /** A one-day track on a date, too short to be part of a journey. */
  function outing(date: string): ActivityTrack {
    return track(north(0), north(10), `${date}T07:00:00Z`, `${date}T08:00:00Z`)
  }

  it('starts a period size on its latest period and keeps the period shown when the tracks are read again', async () => {
    const tracks = ref([outing('2026-01-05'), outing('2026-03-10'), outing('2026-05-02')])
    const map = useGlobalMap(tracks, ref('monday'))

    map.size.value = 'month'
    await nextTick()
    expect(map.period.value?.startDate).toBe('2026-05-01')

    map.index.value = 2
    tracks.value = tracks.value.map((current) => ({ ...current }))
    await nextTick()
    expect(map.period.value?.startDate).toBe('2026-03-01')
    expect(map.visibleTracks.value.map((current) => current.startDate)).toEqual(['2026-03-10'])
  })

  it('keeps the time shown when the period size changes', async () => {
    const map = useGlobalMap(
      ref([outing('2026-03-03'), outing('2026-03-17'), outing('2026-06-01')]),
      ref('monday'),
    )
    map.size.value = 'month'
    await nextTick()
    map.index.value = 0

    map.size.value = 'week'
    await nextTick()
    // The latest week of March with an activity.
    expect(map.period.value).toEqual({ startDate: '2026-03-16', endDate: '2026-03-22' })

    map.size.value = 'year'
    await nextTick()
    expect(map.period.value?.startDate).toBe('2026-01-01')
  })

  it('draws a journey whole in every period it overlaps, and counts each activity in its own', async () => {
    const trek = [
      track(north(0), north(20), '2026-07-31T07:00:00Z', '2026-07-31T16:00:00Z'),
      track(north(20), north(40), '2026-08-01T07:00:00Z', '2026-08-01T16:00:00Z'),
    ]
    const autumn = outing('2026-10-04')
    const map = useGlobalMap(ref([...trek, autumn]), ref('monday'))
    map.size.value = 'month'
    await nextTick()

    expect(map.counts.value).toEqual([1, 1, 0, 1])
    map.index.value = 1
    expect(map.visibleTracks.value).toEqual(trek)
    expect(map.activityCount.value).toBe(1)
    expect(map.journeyCount.value).toBe(1)
    expect(map.categoryCounts.value).toEqual({
      running: 0,
      cycling: 0,
      swimming: 0,
      hiking: 1,
      multisport: 0,
      other: 0,
    })
    expect(map.nextIndex.value).toBe(3)
    expect(map.previousIndex.value).toBe(0)
  })

  it('counts and draws an activity past midnight in the period it started in, as the summary does', async () => {
    const overnight = track(north(0), north(10), '2026-01-31T22:00:00Z', '2026-02-01T01:00:00Z')
    const map = useGlobalMap(ref([overnight, outing('2026-03-10')]), ref('monday'))
    map.size.value = 'month'
    await nextTick()

    expect(map.counts.value).toEqual([1, 0, 1])
    map.index.value = 1
    expect(map.visibleTracks.value).toEqual([])
    expect(map.activityCount.value).toBe(0)
    map.index.value = 0
    expect(map.visibleTracks.value).toEqual([overnight])
    expect(map.activityCount.value).toBe(1)
  })

  it('counts every activity and journey for all time', () => {
    const trek = [
      track(north(0), north(20), '2026-07-31T07:00:00Z', '2026-07-31T16:00:00Z'),
      track(north(20), north(40), '2026-08-01T07:00:00Z', '2026-08-01T16:00:00Z'),
    ]
    const map = useGlobalMap(ref([...trek, outing('2026-10-04')]), ref('monday'))

    expect(map.period.value).toBeNull()
    expect(map.activityCount.value).toBe(3)
    expect(map.journeyCount.value).toBe(1)
  })

  it('counts a multisport activity once, each leg in its sport and itself as multisport, as the summary does', () => {
    const race = triathlon(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z')

    const map = useGlobalMap(ref([race]), ref('monday'))

    expect(map.activityCount.value).toBe(1)
    expect(map.categoryCounts.value).toEqual({
      running: 1,
      cycling: 1,
      swimming: 1,
      hiking: 0,
      multisport: 1,
      other: 0,
    })
  })

  it('counts a leg without a track in its sport, as the summary does', () => {
    const race = triathlon(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z')
    // A pool swim has no GPS, so its leg draws no line.
    const poolSwim: ActivityTrack = {
      ...race,
      lines: race.lines.slice(1),
      legTypes: ['lap_swimming', 'ride', 'run'],
    }

    const map = useGlobalMap(ref([poolSwim]), ref('monday'))

    expect(map.categoryCounts.value).toEqual({
      running: 1,
      cycling: 1,
      swimming: 1,
      hiking: 0,
      multisport: 1,
      other: 0,
    })
  })

  it('counts an activity whose route is not served, in its sport and its period', () => {
    const served = outing('2026-07-01')
    const locked = { ...outing('2026-01-10'), lines: [], detailLocked: true }
    const map = useGlobalMap(ref([served, locked]), ref('monday'))

    expect(map.activityCount.value).toBe(2)
    expect(map.categoryCounts.value.hiking).toBe(2)
    map.size.value = 'month'
    expect(map.counts.value).toEqual([1, 0, 0, 0, 0, 0, 1])
  })

  it('lists a journey once however many of its tracks were hit, most recent outing first', () => {
    const trek = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(north(20), north(40), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
    ]
    const later = outing('2026-08-02')
    const map = useGlobalMap(ref([...trek, later]), ref('monday'))

    map.selectedIds.value = [trek[1]?.activityId ?? '', trek[0]?.activityId ?? '', later.activityId]

    expect(map.outings.value.map((current) => idsOf(current))).toEqual([
      [later.activityId],
      trek.map((current) => current.activityId),
    ])
    expect(map.outings.value[1]?.journey?.id).toBe(trek[0]?.activityId)
    expect(map.highlighted.value).toEqual(
      new Set([later.activityId, ...trek.map((current) => current.activityId)]),
    )
  })

  it('lists every journey with an activity in the period shown, most recent first', async () => {
    const july = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(north(20), north(40), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
    ]
    const august = [
      track(north(100), north(120), '2026-08-08T07:00:00Z', '2026-08-08T16:00:00Z'),
      track(north(120), north(140), '2026-08-09T07:00:00Z', '2026-08-09T16:00:00Z'),
    ]
    const single = outing('2026-07-25')
    const map = useGlobalMap(ref([...july, single, ...august]), ref('monday'))

    expect(map.journeyOutings.value.map((current) => idsOf(current))).toEqual([
      august.map((current) => current.activityId),
      july.map((current) => current.activityId),
    ])
    expect(map.journeyOutings.value[0]?.journey?.id).toBe(august[0]?.activityId)

    map.size.value = 'month'
    await nextTick()
    map.index.value = 0
    expect(map.journeyOutings.value.map((current) => idsOf(current))).toEqual([
      july.map((current) => current.activityId),
    ])
  })

  it('draws and counts only the activities of journeys when asked, and keeps only journeys selected', async () => {
    const trek = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(north(20), north(40), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
    ]
    const single = outing('2026-08-02')
    const map = useGlobalMap(ref([...trek, single]), ref('monday'))
    map.selectedIds.value = [single.activityId, trek[0]?.activityId ?? '']

    map.journeysOnly.value = true
    await nextTick()

    expect(map.visibleTracks.value).toEqual(trek)
    expect(map.outings.value.map((current) => idsOf(current))).toEqual([
      trek.map((current) => current.activityId),
    ])
    // The number of activities still takes every one, for the activities tab; the sports take those drawn.
    expect(map.activityCount.value).toBe(3)
    expect(map.journeyCount.value).toBe(1)
    expect(map.categoryCounts.value.hiking).toBe(2)

    map.size.value = 'month'
    await nextTick()
    // The periods end with the last journey, so the map opens on July rather than on August.
    expect(map.counts.value).toEqual([2])
    expect(map.period.value?.startDate).toBe('2026-07-01')

    map.journeysOnly.value = false
    await nextTick()
    expect(map.counts.value).toEqual([2, 1])
    expect(map.period.value?.startDate).toBe('2026-07-01')
  })

  it('leaves out the sports turned off, while each sport keeps its count', async () => {
    const trek: ActivityTrack[] = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      {
        ...track(north(20), north(40), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
        activityType: 'run',
      },
    ]
    const ride: ActivityTrack = { ...outing('2026-08-02'), activityType: 'ride' }
    const map = useGlobalMap(ref([...trek, ride]), ref('monday'))
    map.selectedIds.value = [ride.activityId, trek[0]?.activityId ?? '']

    map.hiddenCategories.value = new Set(['cycling', 'running'])
    await nextTick()

    expect(map.visibleTracks.value).toEqual([trek[0]])
    expect(map.activityCount.value).toBe(1)
    expect(map.journeyCount.value).toBe(1)
    expect(map.categoryCounts.value).toMatchObject({ hiking: 1, running: 1, cycling: 1 })
    // The ride is no longer drawn, so it leaves the selection; the journey stays, drawn by its hike.
    expect(map.outings.value.map((current) => idsOf(current))).toEqual([
      trek.map((current) => current.activityId),
    ])

    map.hiddenCategories.value = new Set(['hiking', 'running'])
    await nextTick()
    expect(map.journeyCount.value).toBe(0)
    expect(map.journeyOutings.value).toEqual([])
  })

  it('leaves out the legs of a sport turned off while multisport is, and the activity once no leg is left', async () => {
    const race = triathlon(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z')
    const map = useGlobalMap(ref([race]), ref('monday'))
    map.selectedIds.value = [race.activityId]

    map.hiddenCategories.value = new Set(['multisport', 'cycling'])
    await nextTick()

    expect(
      map.visibleTracks.value.map((shown) => shown.lines.map((line) => line.activityType)),
    ).toEqual([['open_water_swimming', 'run']])
    expect(map.activityCount.value).toBe(1)
    expect(map.categoryCounts.value).toMatchObject({ cycling: 1, multisport: 1 })
    expect(map.selectedIds.value).toEqual([race.activityId])

    map.hiddenCategories.value = new Set(['multisport', 'swimming', 'cycling', 'running'])
    await nextTick()

    expect(map.visibleTracks.value).toEqual([])
    expect(map.activityCount.value).toBe(0)
    expect(map.selectedIds.value).toEqual([])
  })

  it('draws a multisport activity whole, with every leg, while only multisport is on', async () => {
    const race = triathlon(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z')
    const map = useGlobalMap(ref([race]), ref('monday'))

    map.hiddenCategories.value = new Set(['swimming', 'cycling', 'running'])
    await nextTick()

    expect(map.visibleTracks.value).toEqual([race])
    expect(map.activityCount.value).toBe(1)
  })

  it('draws only the bike leg of a multisport activity while only cycling is on', async () => {
    const race = triathlon(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z')
    const map = useGlobalMap(ref([race]), ref('monday'))

    map.hiddenCategories.value = new Set(['swimming', 'running', 'multisport'])
    await nextTick()

    expect(
      map.visibleTracks.value.map((shown) => shown.lines.map((line) => line.activityType)),
    ).toEqual([['ride']])
    expect(map.activityCount.value).toBe(1)
  })

  it('shows every activity again once the viewer has no journey left', async () => {
    const trek = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(north(20), north(40), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
    ]
    const single = outing('2026-08-02')
    const tracks = ref([...trek, single])
    const map = useGlobalMap(tracks, ref('monday'))
    map.journeysOnly.value = true
    expect(map.hasJourneys.value).toBe(true)

    tracks.value = [trek[0] as ActivityTrack, single]
    await nextTick()

    expect(map.hasJourneys.value).toBe(false)
    expect(map.journeysOnly.value).toBe(false)
    expect(map.visibleTracks.value).toEqual(tracks.value)
  })

  it('clears the selection when another period is shown', async () => {
    const tracks = [outing('2026-01-05'), outing('2026-03-10')]
    const map = useGlobalMap(ref(tracks), ref('monday'))
    map.size.value = 'month'
    await nextTick()

    map.selectedIds.value = [tracks[1]?.activityId ?? '']
    map.index.value = 0
    await nextTick()

    expect(map.outings.value).toEqual([])
  })
})

describe('findJourneys', () => {
  it('links a multi-day trek whose days start where the previous ended', () => {
    const days = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(north(20.3), north(40), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
      track(north(40), north(60), '2026-07-20T07:00:00Z', '2026-07-20T16:00:00Z'),
    ]

    expect(findJourneys(days)).toEqual([
      {
        id: days[0]?.activityId,
        activityIds: days.map((day) => day.activityId),
        startDate: '2026-07-18',
        endDate: '2026-07-20',
      },
    ])
  })

  it('links across a rest day but not across a longer pause or a gap in place', () => {
    const tracks = [
      track(north(0), north(20), '2026-07-01T07:00:00Z', '2026-07-01T16:00:00Z'),
      track(north(20), north(40), '2026-07-03T07:00:00Z', '2026-07-03T16:00:00Z'),
      track(north(40), north(60), '2026-07-06T07:00:00Z', '2026-07-06T16:00:00Z'),
      track(north(65), north(80), '2026-07-07T07:00:00Z', '2026-07-07T16:00:00Z'),
    ]

    expect(findJourneys(tracks).map((journey) => journey.activityIds)).toEqual([
      [tracks[0]?.activityId, tracks[1]?.activityId],
    ])
  })

  it('never links loops, such as daily runs from home', () => {
    const loops = [1, 2, 3].map((day) => ({
      ...track(HOME, HOME, `2026-07-0${day}T07:00:00Z`, `2026-07-0${day}T08:00:00Z`),
    }))

    expect(findJourneys(loops)).toEqual([])
  })

  it('does not link commutes through home and work', () => {
    const commutes = [1, 2, 3].flatMap((day) => [
      track(HOME, WORK, `2026-07-0${day}T07:00:00Z`, `2026-07-0${day}T07:40:00Z`),
      track(WORK, HOME, `2026-07-0${day}T17:00:00Z`, `2026-07-0${day}T17:40:00Z`),
    ])

    expect(findJourneys(commutes)).toEqual([])
  })

  it('never links at a place used in three different weeks, such as work on a one-way commute', () => {
    // To work on Monday and home on Tuesday, three weeks running.
    const commutes = [
      ['2026-07-06', '2026-07-07'],
      ['2026-07-13', '2026-07-14'],
      ['2026-07-20', '2026-07-21'],
    ].flatMap(([monday, tuesday]) => [
      track(HOME, WORK, `${monday}T07:00:00Z`, `${monday}T07:40:00Z`),
      track(WORK, HOME, `${tuesday}T17:00:00Z`, `${tuesday}T17:40:00Z`),
    ])

    expect(findJourneys(commutes)).toEqual([])
  })

  it('never links at a frequent place whose visits lie across the 180th meridian', () => {
    const west: GeoPoint = { lat: 0, lng: 179.999 }
    const east: GeoPoint = { lat: 0, lng: -179.999 }
    const away = (km: number): GeoPoint => ({ lat: km * KM, lng: 179.999 })
    const tracks = [
      track(east, east, '2026-07-01T07:00:00Z', '2026-07-01T08:00:00Z'),
      track(east, east, '2026-07-08T07:00:00Z', '2026-07-08T08:00:00Z'),
      track(away(20), west, '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(east, away(-20), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
    ]

    expect(findJourneys(tracks)).toEqual([])
    expect(findJourneys(tracks.slice(2))).toHaveLength(1)
  })

  it('measures few of the visits to a place that is soon known to be frequent', () => {
    // A year and a half of daily commutes, every one of them starting and ending in the same two places.
    const day = (index: number): string =>
      new Date(Date.UTC(2025, 0, 1 + index)).toISOString().slice(0, 10)
    const commutes = Array.from({ length: 500 }, (_, index) => [
      track(HOME, WORK, `${day(index)}T07:00:00Z`, `${day(index)}T07:40:00Z`),
      track(WORK, HOME, `${day(index)}T17:00:00Z`, `${day(index)}T17:40:00Z`),
    ]).flat()
    // Each distance measured is one arcsine.
    const measured = vi.spyOn(Math, 'asin')

    expect(findJourneys(commutes)).toEqual([])
    expect(measured.mock.calls.length).toBeLessThan(100 * commutes.length)
    measured.mockRestore()
  })

  it('keeps an out-and-back trek whole, though it passes the same hut twice', () => {
    const hut = north(20)
    const days = [
      track(north(0), hut, '2026-07-13T07:00:00Z', '2026-07-13T16:00:00Z'),
      track(hut, north(40), '2026-07-14T07:00:00Z', '2026-07-14T16:00:00Z'),
      track(north(40), hut, '2026-07-15T07:00:00Z', '2026-07-15T16:00:00Z'),
      track(hut, north(0), '2026-07-16T07:00:00Z', '2026-07-16T16:00:00Z'),
    ]

    expect(findJourneys(days).map((journey) => journey.activityIds)).toEqual([
      days.map((day) => day.activityId),
    ])
  })

  it('keeps a loop from a hut on a rest day inside the trek', () => {
    const hut = north(20)
    const days = [
      track(north(0), hut, '2026-07-13T07:00:00Z', '2026-07-13T16:00:00Z'),
      track(hut, hut, '2026-07-14T09:00:00Z', '2026-07-14T13:00:00Z'),
      track(hut, north(40), '2026-07-15T07:00:00Z', '2026-07-15T16:00:00Z'),
    ]

    expect(findJourneys(days).map((journey) => journey.activityIds)).toEqual([
      days.map((day) => day.activityId),
    ])
  })

  it('does not make a journey of one stage and a loop where it ended', () => {
    const hut = north(20)
    const days = [
      track(north(0), hut, '2026-07-13T07:00:00Z', '2026-07-13T16:00:00Z'),
      track(hut, hut, '2026-07-14T09:00:00Z', '2026-07-14T13:00:00Z'),
    ]

    expect(findJourneys(days)).toEqual([])
  })

  it('closes a round trek once it is back at its start', () => {
    const tracks = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T16:00:00Z'),
      track(north(20), north(0), '2026-07-19T07:00:00Z', '2026-07-19T16:00:00Z'),
      track(north(0), north(30), '2026-07-20T07:00:00Z', '2026-07-20T16:00:00Z'),
    ]

    expect(findJourneys(tracks).map((journey) => journey.activityIds)).toEqual([
      [tracks[0]?.activityId, tracks[1]?.activityId],
    ])
  })

  it('leaves linked activities within one day as separate activities', () => {
    const tracks = [
      track(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z'),
      track(north(20), north(40), '2026-07-18T13:00:00Z', '2026-07-18T16:00:00Z'),
    ]

    expect(findJourneys(tracks)).toEqual([])
  })

  it('takes a multisport activity as one stage, from the start of its first leg to the end of its last', () => {
    const race = triathlon(north(0), north(20), '2026-07-18T07:00:00Z', '2026-07-18T11:00:00Z')
    const onward = track(north(20), north(40), '2026-07-19T07:00:00Z', '2026-07-19T11:00:00Z')

    expect(findJourneys([race, onward]).map((journey) => journey.activityIds)).toEqual([
      [race.activityId, onward.activityId],
    ])
  })
})

describe('clusterPoints', () => {
  it('groups the points within the radius of the first point of their group, each point once', () => {
    const points = [
      { x: 0, y: 0 },
      { x: 30, y: 0 },
      { x: 0, y: 39 },
      { x: 200, y: 200 },
      { x: 205, y: 210 },
      { x: 500, y: 0 },
    ]

    expect(clusterPoints(points, 40)).toEqual([[0, 1, 2], [3, 4], [5]])
  })

  it('leaves apart two points in neighbouring cells that are farther than the radius', () => {
    expect(
      clusterPoints(
        [
          { x: 39, y: 0 },
          { x: 81, y: 0 },
        ],
        40,
      ),
    ).toEqual([[0], [1]])
  })
})

describe('mountMapLibreOverview', () => {
  afterEach(() => {
    maps.length = 0
    document.body.replaceChildren()
  })

  /** Mounts an overview of the tracks on a loaded map. */
  function mountOverview(tracks: MapOverviewTrack[], dots = true) {
    const target = document.createElement('div')
    target.setAttribute('aria-label', 'Global map')
    document.body.append(target)
    const onSelect = vi.fn<(ids: string[]) => void>()
    const options = { tracks, highlighted: new Set<string>(), dots, onSelect, clusterLabel: String }
    const overview = mountMapLibreOverview(target, options, {
      tileUrl: 'https://tiles.test/{z}/{x}/{y}.png',
      attribution: '',
    })
    const map = maps[0]!
    map.load()
    const idsIn = (source: string): unknown[] =>
      map.data[source]!.features.map(({ properties }) => properties?.id)
    return { target, onSelect, options, overview, map, idsIn }
  }

  /** The bubbles on a map. */
  function bubblesOf(target: HTMLElement): HTMLButtonElement[] {
    return [...target.querySelectorAll('button')]
  }

  /** A track of one line. */
  function single(id: string, points: GeoPoint[]): MapOverviewTrack {
    return { id, color: 'red', lines: [{ color: 'red', points }] }
  }

  /** A track too small to read unless the map is close to it. */
  function tiny(id: string, at: GeoPoint): MapOverviewTrack {
    return single(id, [at, { lat: at.lat + 0.0001, lng: at.lng + 0.0001 }])
  }

  const LONG = single('long', [HOME, { lat: 45.2, lng: 6.2 }])

  it('draws a track of several lines in their own colours under one id', () => {
    const { map } = mountOverview([
      {
        id: 'race',
        color: 'teal',
        lines: [
          { color: 'blue', points: [HOME, WORK] },
          { color: 'green', points: [WORK, { lat: 45.2, lng: 6.2 }] },
        ],
      },
    ])
    expect(map.data['endurain-tracks']?.features.map(({ properties }) => properties)).toEqual([
      { id: 'race', color: 'blue' },
      { id: 'race', color: 'green' },
    ])
  })

  it('draws small tracks as dots, and close ones as a bubble that counts them', () => {
    const { target, idsIn } = mountOverview([
      LONG,
      tiny('alone', north(15)),
      tiny('a', HOME),
      tiny('b', HOME),
    ])
    expect(idsIn('endurain-tracks')).toEqual(['long'])
    expect(idsIn('endurain-dots')).toEqual(['alone'])
    expect(bubblesOf(target).map((bubble) => [bubble.textContent, bubble.title])).toEqual([
      ['2', '2'],
    ])
  })

  it('draws every track as its line when dots are off', () => {
    const { target, idsIn } = mountOverview([LONG, tiny('a', HOME), tiny('b', HOME)], false)
    expect(idsIn('endurain-tracks')).toEqual(['long', 'a', 'b'])
    expect(bubblesOf(target)).toEqual([])
  })

  it('turns dots into lines once the map is close enough', () => {
    const { target, map, idsIn } = mountOverview([LONG, tiny('a', HOME), tiny('b', HOME)])
    map.jumpTo({ center: [HOME.lng, HOME.lat], zoom: 18 })
    expect(idsIn('endurain-tracks')).toEqual(['long', 'a', 'b'])
    expect(bubblesOf(target)).toEqual([])
  })

  it('zooms in on the tracks of a clicked bubble, or lists them when it cannot', () => {
    const { target, map, onSelect } = mountOverview([LONG, tiny('a', HOME), tiny('b', HOME)])
    const zoom = map.getZoom()
    bubblesOf(target)[0]!.click()
    expect(map.getZoom()).toBeGreaterThan(zoom)
    expect(onSelect).not.toHaveBeenCalled()

    document.body.replaceChildren()
    maps.length = 0
    const still = (id: string): MapOverviewTrack => single(id, [HOME, HOME])
    const same = mountOverview([still('c'), still('d')])
    same.map.jumpTo({ center: [HOME.lng, HOME.lat], zoom: 18 })
    bubblesOf(same.target)[0]!.click()
    expect(same.onSelect).toHaveBeenCalledExactlyOnceWith(['c', 'd'])
  })

  it('lists every track under a click once, and zooms in on a clicked dot', () => {
    const { map, onSelect } = mountOverview([LONG, tiny('alone', north(15))])
    map.under = { 'endurain-tracks': ['long', 'long'], 'endurain-dots': ['alone'] }
    const zoom = map.getZoom()
    map.fire('click')
    expect(onSelect).toHaveBeenCalledExactlyOnceWith(['long', 'alone'])
    expect(map.getZoom()).toBeGreaterThan(zoom)
  })

  it('lists the tracks at its centre when Enter is pressed on it, those of a bubble too', () => {
    const { target, map, onSelect } = mountOverview([LONG, tiny('a', HOME), tiny('b', HOME)])
    map.under = { 'endurain-tracks': ['long'] }
    const canvas = map.getCanvas()
    expect(canvas.getAttribute('aria-label')).toBe('Global map')
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'a' }))
    expect(onSelect).not.toHaveBeenCalled()
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }))
    expect(onSelect).toHaveBeenLastCalledWith(['long'])

    map.jumpTo({ center: [HOME.lng, HOME.lat], zoom: map.getZoom() })
    Object.defineProperty(bubblesOf(target)[0], 'offsetWidth', { value: 28 })
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }))
    expect(onSelect).toHaveBeenLastCalledWith(['long', 'a', 'b'])
  })

  it('emphasises the highlighted and hovered tracks and dims the rest', () => {
    const { map, options, overview, idsIn } = mountOverview([LONG, tiny('alone', north(15))])
    const drawn = map.data['endurain-tracks']
    map.under = { 'endurain-tracks': ['long'] }
    map.fire('mousemove')
    expect(idsIn('endurain-emphasised')).toEqual(['long'])
    expect(map.getCanvas().style.cursor).toBe('pointer')

    map.fire('mouseout')
    expect(idsIn('endurain-emphasised')).toEqual([])
    expect(map.getCanvas().style.cursor).toBe('')
    overview.update({ ...options, highlighted: new Set(['long', 'alone']) })
    expect(idsIn('endurain-emphasised')).toEqual(['long'])
    // Every track is drawn again when its source or a filter on it changes, too much for each hover.
    expect(map.data['endurain-tracks']).toBe(drawn)
    expect(map.paint['endurain-tracks.line-opacity']).toBe(0.25)
    expect(map.data['endurain-dots']?.features[0]?.properties).toMatchObject({
      radius: 7,
      opacity: 1,
    })
  })

  it('outlines the dots in the card colour of the theme in use', () => {
    const root = document.documentElement
    root.style.setProperty('--card', '#ffffff')
    const { map, options, overview } = mountOverview([tiny('alone', HOME)])
    expect(map.paint['endurain-dots.circle-stroke-color']).toBe('#ffffff')

    root.style.setProperty('--card', '#1c1c1a')
    overview.update(options)
    expect(map.paint['endurain-dots.circle-stroke-color']).toBe('#1c1c1a')
    root.style.removeProperty('--card')
  })

  it('draws and centres on a track across the 180th meridian as the short crossing it is', () => {
    const { map } = mountOverview([
      single('crossing', [
        { lat: 0, lng: 179.9 },
        { lat: 0, lng: -179.9 },
      ]),
    ])
    const [feature] = map.data['endurain-tracks']!.features
    const [from, to] = (feature!.geometry as LineString).coordinates
    expect(Math.abs(to![0]! - from![0]!)).toBeCloseTo(0.2)
    expect(Math.abs(map.getCenter().lng)).toBeCloseTo(180)
  })

  it('keeps the view when new tracks are in it, and moves to them when none is', () => {
    const { map, options, overview } = mountOverview([LONG])
    const before = map.getCenter()
    overview.update({ ...options, tracks: [LONG, tiny('a', HOME)] })
    expect(map.getCenter()).toBe(before)
    overview.update({
      ...options,
      tracks: [
        single('far', [
          { lat: 10, lng: 10 },
          { lat: 10.1, lng: 10.1 },
        ]),
      ],
    })
    expect(map.getCenter().lng).toBeCloseTo(10.05)
  })
})
