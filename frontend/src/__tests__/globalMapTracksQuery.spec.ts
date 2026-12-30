import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, ref } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityTrackDto } from '@/features/activities/types'

import { apiFetch, HttpError } from '@/services/http'
import { useActivityTracksQuery } from '@/features/activities/composables/useActivities'
import { activityUuid } from './fixtures/activity'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

/** One activity of the tracks route. */
function dto(n: number): ActivityTrackDto {
  return {
    activity_id: activityUuid(n),
    activity_type: 'run',
    name: `Run ${n}`,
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
}

/** A slice of the tracks route. */
function slice(items: ActivityTrackDto[], nextCursor: string | null) {
  return { items, num_records: 200, next_cursor: nextCursor, detail_days: 30 }
}

/** A request that answers only by failing once its signal aborts, as a slice still being read when the map closes. */
function untilAborted(_path: string, init?: RequestInit): Promise<never> {
  return new Promise((_, reject) => {
    init?.signal?.addEventListener('abort', () => reject(init.signal?.reason))
  })
}

/** Mounts a map that reads the tracks through the client. */
function mountMap(client: QueryClient) {
  const Map = defineComponent({
    setup: () => useActivityTracksQuery(),
    template: '<div />',
  })
  return mount(Map, { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } })
}

/** The paths of the requests sent. */
function paths(): unknown[] {
  return vi.mocked(apiFetch).mock.calls.map(([path]) => path)
}

describe('useActivityTracksQuery', () => {
  afterEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('reads every slice, past an empty one, before giving the tracks', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(slice([dto(1)], 'first'))
      .mockResolvedValueOnce(slice([], 'second'))
      .mockResolvedValueOnce(slice([dto(2)], null))

    const tracks = mountMap(new QueryClient()).vm
    expect(tracks.isPending).toBe(true)
    await flushPromises()

    expect(tracks.data?.map((track) => track.activityId)).toEqual([
      activityUuid(1),
      activityUuid(2),
    ])
    expect(tracks.isPending).toBe(false)
    expect(tracks.detailDays).toBe(30)
    expect(paths()).toEqual([
      '/activities/tracks?num_records=200',
      '/activities/tracks?num_records=200&cursor=first',
      '/activities/tracks?num_records=200&cursor=second',
    ])
  })

  it('keeps the slices read when the map closes mid-walk, and carries on from them when it opens again', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(slice([dto(1)], 'first'))
      .mockImplementationOnce(untilAborted)
      .mockResolvedValueOnce(slice([dto(2)], null))
    const client = new QueryClient()

    const first = mountMap(client)
    await flushPromises()
    first.unmount()
    await flushPromises()
    const tracks = mountMap(client).vm
    await flushPromises()

    expect(paths()).toEqual([
      '/activities/tracks?num_records=200',
      '/activities/tracks?num_records=200&cursor=first',
      '/activities/tracks?num_records=200&cursor=first',
    ])
    expect(tracks.data?.map((track) => track.activityId)).toEqual([
      activityUuid(1),
      activityUuid(2),
    ])
  })

  it('stops at a slice that fails, and carries on from it on retry', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(slice([dto(1)], 'first'))
      .mockRejectedValueOnce(new HttpError(500, 'Internal Server Error'))
      .mockResolvedValueOnce(slice([dto(2)], null))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

    const tracks = mountMap(client).vm
    await flushPromises()

    expect(tracks.isError).toBe(true)
    expect(tracks.data).toBeUndefined()
    expect(apiFetch).toHaveBeenCalledTimes(2)

    await tracks.retry()
    await flushPromises()

    expect(tracks.isError).toBe(false)
    expect(tracks.data?.map((track) => track.activityId)).toEqual([
      activityUuid(1),
      activityUuid(2),
    ])
    expect(paths()).toEqual([
      '/activities/tracks?num_records=200',
      '/activities/tracks?num_records=200&cursor=first',
      '/activities/tracks?num_records=200&cursor=first',
    ])
  })

  it('reads the tracks again on retry when what failed was reading them again', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(slice([dto(1)], 'first'))
      .mockImplementationOnce(untilAborted)
      .mockRejectedValueOnce(new HttpError(500, 'Internal Server Error'))
      .mockResolvedValueOnce(slice([dto(3), dto(1)], null))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const first = mountMap(client)
    await flushPromises()
    first.unmount()
    await flushPromises()
    // An activity stored while the map is closed marks the slice read stale.
    await client.invalidateQueries({ refetchType: 'none' })

    const tracks = mountMap(client).vm
    await flushPromises()
    expect(tracks.isError).toBe(true)

    await tracks.retry()
    await flushPromises()

    expect(tracks.data?.map((track) => track.activityId)).toEqual([
      activityUuid(3),
      activityUuid(1),
    ])
    expect(paths().slice(2)).toEqual([
      '/activities/tracks?num_records=200',
      '/activities/tracks?num_records=200',
    ])
  })
})
