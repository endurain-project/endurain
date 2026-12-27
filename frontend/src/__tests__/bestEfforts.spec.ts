import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityIngestionJob } from '@/features/upload/types'

import {
  useActivityBestEffortsQuery,
  useBestEffortHistoryQuery,
  useUserRecordsQuery,
} from '@/features/activities/composables/useBestEfforts'
import {
  useDeleteActivityMutation,
  useEditActivityMutation,
} from '@/features/activities/composables/useActivityDetail'
import { deleteActivity, editActivity } from '@/features/activities/services/activities'
import {
  fetchActivityBestEfforts,
  fetchBestEffortHistory,
  fetchUserRecords,
} from '@/features/activities/services/bestEfforts'
import { useFollowUserMutation } from '@/features/followers/composables/useFollowers'
import { followUser } from '@/features/followers/services/followers'
import { uploadActivityFile } from '@/features/upload/services/upload'
import { useUploadActivityFileMutation } from '@/features/upload/composables/useUpload'
import { apiFetch } from '@/services/http'
import { followJob } from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'
import { activityUuid, makeActivity, userUuid } from './fixtures/activity'
import { makeActivityBestEffortDto, makeBestEffortDto } from './fixtures/bestEfforts'

const { auth } = vi.hoisted(() => ({ auth: { isAuthenticated: true } }))

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  deleteActivity: vi.fn<typeof deleteActivity>(),
  editActivity: vi.fn<typeof editActivity>(),
}))
vi.mock('@/features/followers/services/followers', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/followers/services/followers')>()),
  followUser: vi.fn<typeof followUser>(),
}))
vi.mock('@/features/upload/services/upload', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/upload/services/upload')>()),
  uploadActivityFile: vi.fn<typeof uploadActivityFile>(),
}))
vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  followJob: vi.fn<typeof followJob>(),
}))
vi.mock('@/composables/useRealtime', () => ({
  jobPollInterval: (fastMs: number) => fastMs,
  isJobHintFor: () => false,
  useRealtime: () => ({ on: () => () => undefined }),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(auth.isAuthenticated) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => auth }))

const ACTIVITY_ID = activityUuid(5)
const USER_ID = userUuid(7)

let wrapper: ReturnType<typeof mount> | undefined

function mountHook<T>(client: QueryClient, hook: () => T): T {
  let result: T | undefined
  wrapper = mount(
    defineComponent({
      setup() {
        result = hook()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } },
  )
  return result as T
}

beforeEach(() => {
  auth.isAuthenticated = true
  vi.mocked(apiFetch).mockReset()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

describe('best efforts services', () => {
  it('reads every page of an activity and maps a row', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({
        items: [makeActivityBestEffortDto({ rank_when_set: 2 })],
        next: 2,
      })
      .mockResolvedValueOnce({ items: [makeActivityBestEffortDto()], next: null })

    const rows = await fetchActivityBestEfforts(ACTIVITY_ID)

    expect(rows).toHaveLength(2)
    expect(rows[0]).toEqual({
      recordType: 'run_5k',
      activityId: activityUuid(1),
      activityStartAt: '2026-03-05T12:00:00Z',
      timezone: 'UTC',
      elapsedSeconds: 1200,
      distanceMeters: 5000,
      averagePowerWatts: null,
      elevationGainMeters: null,
      startOffsetSeconds: 65,
      endOffsetSeconds: 1265,
      rankWhenSet: 2,
    })
    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toContain(
      `/activities/${ACTIVITY_ID}/best-efforts?`,
    )
  })

  it('reads the records of a sport', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      records: [{ record_type: 'run_5k', efforts: [makeBestEffortDto()] }],
    })

    const records = await fetchUserRecords(USER_ID, 'run')

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe(`/users/${USER_ID}/records?sport=run`)
    expect(records[0]?.recordType).toBe('run_5k')
    expect(records[0]?.efforts[0]?.elapsedSeconds).toBe(1200)
  })

  it.each([
    [null, `/users/${USER_ID}/best-efforts?record_type=run_5k`],
    ['abc=', `/users/${USER_ID}/best-efforts?record_type=run_5k&cursor=abc%3D`],
  ])('reads a slice of the history after the cursor %s', async (cursor, path) => {
    vi.mocked(apiFetch).mockResolvedValue({
      items: [makeBestEffortDto()],
      num_records: 50,
      next_cursor: null,
      detail_days: 30,
    })

    const slice = await fetchBestEffortHistory(USER_ID, 'run_5k', cursor)

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe(path)
    expect(slice).toMatchObject({ nextCursor: null, detailDays: 30 })
    expect(slice.items).toHaveLength(1)
  })
})

describe('best efforts queries', () => {
  it.each([
    ['for an anonymous viewer', false, true],
    ['until it is enabled', true, false],
  ])('makes no request %s', async (_name, isAuthenticated, enabled) => {
    auth.isAuthenticated = isAuthenticated

    mountHook(new QueryClient(), () => useActivityBestEffortsQuery(ACTIVITY_ID, enabled))
    await flushPromises()

    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('reads the records of the sport chosen', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ records: [] })
    const sport = ref<'run' | 'bike'>('run')

    mountHook(new QueryClient(), () => useUserRecordsQuery(USER_ID, sport))
    await flushPromises()
    sport.value = 'bike'
    await flushPromises()

    expect(vi.mocked(apiFetch).mock.calls.map(([path]) => path)).toEqual([
      `/users/${USER_ID}/records?sport=run`,
      `/users/${USER_ID}/records?sport=bike`,
    ])
  })

  it('follows the cursor of the history until the last slice', async () => {
    const slice = (next_cursor: string | null) => ({
      items: [makeBestEffortDto()],
      num_records: 1,
      next_cursor,
      detail_days: null,
    })
    vi.mocked(apiFetch).mockResolvedValueOnce(slice('abc')).mockResolvedValueOnce(slice(null))
    const query = mountHook(new QueryClient(), () => useBestEffortHistoryQuery(USER_ID, 'run_5k'))
    await flushPromises()
    expect(query.hasNextPage.value).toBe(true)

    await query.fetchNextPage()
    await flushPromises()

    expect(vi.mocked(apiFetch).mock.calls[1]?.[0]).toContain('cursor=abc')
    expect(query.data.value?.pages).toHaveLength(2)
    expect(query.hasNextPage.value).toBe(false)
  })
})

describe('best efforts follow what changes them', () => {
  const KEYS = {
    activity: queryKeys.activities.activityBestEfforts(ACTIVITY_ID),
    records: queryKeys.activities.userRecords(USER_ID, 'run'),
    history: queryKeys.activities.bestEffortHistory(USER_ID, 'run_5k'),
  }

  function seededClient(): QueryClient {
    const client = new QueryClient()
    for (const key of Object.values(KEYS)) {
      client.setQueryData(key, [])
    }
    return client
  }

  const stale = (client: QueryClient): string[] =>
    Object.entries(KEYS)
      .filter(([, key]) => client.getQueryState(key)?.isInvalidated)
      .map(([name]) => name)

  it('keys all three under the activities domain', () => {
    for (const key of Object.values(KEYS)) {
      expect(key[0]).toBe('activities')
    }
  })

  // Hiding an activity, and every privacy switch, is an edit.
  it('an edit of an activity refreshes all three', async () => {
    const client = seededClient()
    vi.mocked(editActivity).mockResolvedValue(makeActivity({ id: ACTIVITY_ID, version: 2 }))
    const mutation = mountHook(client, useEditActivityMutation)

    await mutation.mutateAsync({
      id: ACTIVITY_ID,
      input: { name: 'Morning run', description: '', privateNotes: '' },
      version: 1,
    })
    await flushPromises()

    expect(stale(client)).toEqual(Object.keys(KEYS))
  })

  it('a deleted activity is dropped instead of read again, and the others are refreshed', async () => {
    const client = seededClient()
    vi.mocked(deleteActivity).mockResolvedValue()
    const mutation = mountHook(client, useDeleteActivityMutation)

    await mutation.mutateAsync({ id: ACTIVITY_ID, version: 1 })
    await flushPromises()

    expect(client.getQueryState(KEYS.activity)).toBeUndefined()
    expect(stale(client)).toEqual(['records', 'history'])
  })

  it('an upload refreshes all three', async () => {
    const client = seededClient()
    const job: ActivityIngestionJob = {
      id: activityUuid(90),
      kind: 'activity_upload',
      status: 'succeeded',
      activity_ids: [],
      created_at: '2026-03-05T07:30:00Z',
      updated_at: '2026-03-05T07:30:00Z',
    }
    vi.mocked(uploadActivityFile).mockResolvedValue(job)
    vi.mocked(followJob).mockResolvedValue(job)
    const mutation = mountHook(client, useUploadActivityFileMutation)

    await mutation.mutateAsync(new File(['x'], 'a.fit'))
    await flushPromises()

    expect(stale(client)).toEqual(Object.keys(KEYS))
  })

  // What another person's records show depends on whom the viewer follows.
  it('following a user refreshes the records and histories', async () => {
    const client = seededClient()
    vi.mocked(followUser).mockResolvedValue()
    const mutation = mountHook(client, useFollowUserMutation)

    await mutation.mutateAsync(userUuid(3))
    await flushPromises()

    expect(stale(client)).toContain('records')
    expect(stale(client)).toContain('history')
  })
})
