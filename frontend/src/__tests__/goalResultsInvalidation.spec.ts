import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, useQuery, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityFeedSlice, ActivityMedia } from '@/features/activities/types'
import type { GoalInput } from '@/features/goals/types'
import type { ActivityIngestionJob } from '@/features/upload/types'

import { invalidateActivityData } from '@/composables/useInvalidatingMutation'
import { editActivity, refreshActivities } from '@/features/activities/services/activities'
import { useEditActivityMutation } from '@/features/activities/composables/useActivityDetail'
import {
  useCreateGoalMutation,
  useDeleteGoalMutation,
  useUpdateGoalMutation,
} from '@/features/goals/composables/useGoals'
import { useRefreshActivitiesMutation } from '@/features/home/composables/useHome'
import { useBulkImportJobQuery } from '@/features/import/composables/useImport'
import { uploadActivityFile } from '@/features/upload/services/upload'
import { useUploadActivityFileMutation } from '@/features/upload/composables/useUpload'
import { useProfileImportQuery } from '@/features/profile/composables/useDataTransfer'
import { fetchJob, followJob, listJobs } from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'
import { activityUuid, userUuid } from './fixtures/activity'

vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  editActivity: vi.fn<typeof editActivity>(),
  refreshActivities: vi.fn<typeof refreshActivities>(),
}))
vi.mock('@/features/goals/services/goals', () => ({
  createGoal: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
  updateGoal: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
  deleteGoal: vi.fn<() => Promise<void>>().mockResolvedValue(undefined),
}))
vi.mock('@/features/upload/services/upload', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/upload/services/upload')>()),
  uploadActivityFile: vi.fn<typeof uploadActivityFile>(),
}))
vi.mock('@/services/jobStatus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/jobStatus')>()),
  fetchJob: vi.fn<typeof fetchJob>(),
  followJob: vi.fn<typeof followJob>(),
  listJobs: vi.fn<typeof listJobs>(),
}))
vi.mock('@/composables/useRealtime', () => ({
  jobPollInterval: (fastMs: number) => fastMs,
  isJobHintFor: () => false,
  useRealtime: () => ({ on: () => () => undefined }),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

const completedJob = {
  id: '00000000-0000-4000-8000-0000000000a1',
  status: 'succeeded',
  activity_ids: [],
} as unknown as ActivityIngestionJob

let wrapper: ReturnType<typeof mount> | undefined

/** A client with a goal-results entry and one activities list cached, both fresh. */
function seededClient(): QueryClient {
  const client = new QueryClient()
  client.setQueryData(queryKeys.goals.results(), [])
  client.setQueryData(queryKeys.activities.stats(userUuid(1), 'week'), {})
  return client
}

const goalResultsStale = (client: QueryClient): boolean | undefined =>
  client.getQueryState(queryKeys.goals.results())?.isInvalidated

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
  vi.mocked(followJob).mockResolvedValue(completedJob as never)
  vi.mocked(fetchJob).mockResolvedValue(completedJob as never)
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

describe('activities follow goal changes, as they carry the goals they completed', () => {
  const goal = { interval: 'weekly', activityType: 'run', goalType: 'distance' } as GoalInput

  it.each([
    [
      'created',
      (client: QueryClient) => mountHook(client, useCreateGoalMutation).mutateAsync(goal),
    ],
    [
      'changed',
      (client: QueryClient) =>
        mountHook(client, useUpdateGoalMutation).mutateAsync({ id: 'g', input: goal, version: 1 }),
    ],
    [
      'deleted',
      (client: QueryClient) =>
        mountHook(client, useDeleteGoalMutation).mutateAsync({ id: 'g', version: 1 }),
    ],
  ])('a goal that is %s marks the activities stale', async (_change, write) => {
    const client = seededClient()

    await write(client)
    await flushPromises()

    expect(goalResultsStale(client)).toBe(true)
    expect(
      client.getQueryState(queryKeys.activities.stats(userUuid(1), 'week'))?.isInvalidated,
    ).toBe(true)
  })
})

describe('goal results follow activity changes', () => {
  it('invalidateActivityData marks goal results and activities stale, honouring exclusions', async () => {
    const client = seededClient()
    client.setQueryData(queryKeys.activities.owners(), [])

    await invalidateActivityData(client, [queryKeys.activities.owners()])

    expect(goalResultsStale(client)).toBe(true)
    expect(
      client.getQueryState(queryKeys.activities.stats(userUuid(1), 'week'))?.isInvalidated,
    ).toBe(true)
    expect(client.getQueryState(queryKeys.activities.owners())?.isInvalidated).toBe(false)
  })

  it('an activity edit refreshes goal results', async () => {
    const client = seededClient()
    vi.mocked(editActivity).mockResolvedValue({ id: activityUuid(3) } as Awaited<
      ReturnType<typeof editActivity>
    >)
    const mutation = mountHook(client, useEditActivityMutation)

    await mutation.mutateAsync({ id: activityUuid(3), input: {} as never, version: 1 })
    await flushPromises()

    expect(goalResultsStale(client)).toBe(true)
  })

  it('a provider refresh refreshes goal results', async () => {
    const client = seededClient()
    vi.mocked(refreshActivities).mockResolvedValue(completedJob)
    const mutation = mountHook(client, useRefreshActivitiesMutation)

    await mutation.mutateAsync()
    await flushPromises()

    expect(goalResultsStale(client)).toBe(true)
  })

  it('refreshes the feed without refetching every mounted gallery after a provider sync', async () => {
    const client = seededClient()
    vi.mocked(refreshActivities).mockResolvedValue(completedJob)
    const fetchMedia = vi.fn<() => Promise<ActivityMedia[]>>().mockResolvedValue([])
    const fetchFeed = vi.fn<() => Promise<ActivityFeedSlice>>().mockResolvedValue({
      items: [],
      nextCursor: null,
      owners: new Map(),
    })
    const mediaKeys = Array.from({ length: 360 }, (_, i) =>
      queryKeys.activities.media(activityUuid(i + 1)),
    )
    for (const key of mediaKeys) client.setQueryData(key, [])

    const mutation = mountHook(client, () => {
      useQuery({ queryKey: queryKeys.activities.userFeed(userUuid(1), 25), queryFn: fetchFeed })
      for (const queryKey of mediaKeys) {
        useQuery({ queryKey, queryFn: fetchMedia, staleTime: 300_000 })
      }
      return useRefreshActivitiesMutation()
    })
    await flushPromises()
    expect(fetchFeed).toHaveBeenCalledTimes(1)
    expect(fetchMedia).not.toHaveBeenCalled()

    await mutation.mutateAsync()
    await flushPromises()
    expect(fetchFeed).toHaveBeenCalledTimes(2)
    expect(fetchMedia).toHaveBeenCalledTimes(0)

    await client.invalidateQueries({ queryKey: queryKeys.activities.media(activityUuid(1)) })
    await flushPromises()
    expect(fetchMedia).toHaveBeenCalledTimes(1)
  })

  it('a provider sync marks the detail of existing activities stale, as it can recompute one', async () => {
    const client = seededClient()
    client.setQueryData(queryKeys.activities.streams(activityUuid(1)), [])
    client.setQueryData(queryKeys.activities.owner(userUuid(1)), {})
    vi.mocked(refreshActivities).mockResolvedValue(completedJob)
    const mutation = mountHook(client, useRefreshActivitiesMutation)

    await mutation.mutateAsync()
    await flushPromises()

    expect(client.getQueryState(queryKeys.activities.streams(activityUuid(1)))?.isInvalidated).toBe(
      true,
    )
    expect(client.getQueryState(queryKeys.activities.owner(userUuid(1)))?.isInvalidated).toBe(false)
  })

  it('an activity upload leaves the photos and owners of other activities alone', async () => {
    const client = seededClient()
    client.setQueryData(queryKeys.activities.media(activityUuid(1)), [])
    client.setQueryData(queryKeys.activities.owner(userUuid(1)), {})
    vi.mocked(uploadActivityFile).mockResolvedValue(completedJob)
    const mutation = mountHook(client, useUploadActivityFileMutation)

    await mutation.mutateAsync(new File(['x'], 'a.fit'))
    await flushPromises()

    expect(client.getQueryState(queryKeys.activities.media(activityUuid(1)))?.isInvalidated).toBe(
      false,
    )
    expect(client.getQueryState(queryKeys.activities.owner(userUuid(1)))?.isInvalidated).toBe(false)
  })

  it('an activity upload refreshes goal results', async () => {
    const client = seededClient()
    vi.mocked(uploadActivityFile).mockResolvedValue(completedJob)
    const mutation = mountHook(client, useUploadActivityFileMutation)

    await mutation.mutateAsync(new File(['x'], 'a.fit'))
    await flushPromises()

    expect(goalResultsStale(client)).toBe(true)
  })

  it('a finished bulk import refreshes goal results', async () => {
    const client = seededClient()
    mountHook(client, () =>
      useBulkImportJobQuery(ref<string | null>('00000000-0000-4000-8000-0000000000a1')),
    )

    await vi.waitFor(() => expect(goalResultsStale(client)).toBe(true))
  })

  it('a finished profile import refreshes goal results', async () => {
    const client = seededClient()
    const running = {
      id: '00000000-0000-4000-8000-0000000000b1',
      kind: 'profile_import',
      status: 'running',
      imported: null,
    }
    vi.mocked(listJobs).mockResolvedValue({ items: [running], num_records: 1 } as never)
    vi.mocked(fetchJob).mockResolvedValue(running as never)
    mountHook(client, useProfileImportQuery)
    await flushPromises()

    client.setQueryData(queryKeys.jobs.detail('00000000-0000-4000-8000-0000000000b1'), {
      ...running,
      status: 'succeeded',
    })
    await flushPromises()

    expect(goalResultsStale(client)).toBe(true)
  })
})
