import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ActivityDetail } from '@/features/activities/types'

import { queryKeys } from '@/services/queryKeys'
import {
  fetchActivityDetail,
  fetchActivityLaps,
  fetchActivityLegs,
  fetchActivitySets,
  fetchActivityWorkoutSteps,
} from '@/features/activities/services/activities'
import { fetchActivityMedia } from '@/features/activities/services/activityMedia'
import {
  fetchActivityBestEfforts,
  mapActivityBestEffort,
} from '@/features/activities/services/bestEfforts'
import { useActivityBestEffortsQuery } from '@/features/activities/composables/useBestEfforts'
import {
  useActivityDetailLockQuery,
  useActivityLapsQuery,
  useActivityLegsQuery,
  useActivityMediaQuery,
  useActivityOriginalFileQuery,
  useActivityOwnerQuery,
  useActivityQuery,
  useActivitySetsQuery,
  useActivityWorkoutStepsQuery,
} from '@/features/activities/composables/useActivityDetail'

import { makeActivity, makeActivitySummary, activityUuid, userUuid } from './fixtures/activity'
import { makeActivityBestEffortDto } from './fixtures/bestEfforts'

const ACTIVITY_ID = activityUuid(5)

vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))

const auth = vi.hoisted(() => ({ isAuthenticated: true }))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => auth }))

vi.mock('@/features/activities/services/activityMedia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activityMedia')>()),
  fetchActivityMedia: vi.fn<(id: string) => Promise<unknown[]>>(),
}))

vi.mock('@/features/activities/services/bestEfforts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/bestEfforts')>()),
  fetchActivityBestEfforts: vi.fn<(id: string) => Promise<never[]>>(),
}))

vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  fetchActivityDetail: vi.fn<(id: string) => Promise<ActivityDetail | null>>(),
  fetchActivityLaps: vi.fn<(id: string) => Promise<unknown[]>>(),
  fetchActivityLegs: vi.fn<(id: string) => Promise<unknown[]>>(),
  fetchActivitySets: vi.fn<(id: string) => Promise<unknown[]>>(),
  fetchActivityWorkoutSteps: vi.fn<(id: string) => Promise<unknown[]>>(),
}))

const lap = { id: activityUuid(1) } as ActivityDetail['laps'] extends (infer T)[] | null ? T : never

const detail: ActivityDetail = {
  activity: makeActivity({ id: ACTIVITY_ID }),
  laps: [lap],
  sets: [],
  lengths: [],
  climbs: [],
  bestEfforts: [],
  workoutSteps: [],
  legs: [],
  owner: null,
  originalFileFormat: null,
  detailLock: {
    locked: false,
    days: null,
    laps: false,
    workout: false,
    lengths: false,
    climbs: false,
    bestEfforts: false,
  },
}

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  auth.isAuthenticated = true
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

function mountWith(queryClient: QueryClient, setup: () => void): void {
  wrapper = mount(
    defineComponent({
      setup() {
        setup()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient }]] } },
  )
}

describe('useActivityQuery', () => {
  it('exposes just the activity', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue(detail)
    let query: ReturnType<typeof useActivityQuery> | undefined
    mountWith(new QueryClient(), () => {
      query = useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()

    expect(query?.data.value).toEqual(detail.activity)
  })

  it('exposes null when the activity is missing or not shareable', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue(null)
    let query: ReturnType<typeof useActivityQuery> | undefined
    mountWith(new QueryClient(), () => {
      query = useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()

    expect(query?.data.value).toBeNull()
  })

  it('seeds the collections it carried, so their queries make no request', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue(detail)
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    wrapper?.unmount()

    let laps: ReturnType<typeof useActivityLapsQuery> | undefined
    mountWith(queryClient, () => {
      laps = useActivityLapsQuery(ACTIVITY_ID, true)
      useActivitySetsQuery(ACTIVITY_ID, true)
      useActivityWorkoutStepsQuery(ACTIVITY_ID, true)
    })
    await flushPromises()

    expect(laps?.data.value).toEqual([lap])
    expect(queryClient.getQueryData(queryKeys.activities.sets(ACTIVITY_ID))).toEqual([])
    expect(fetchActivityLaps).not.toHaveBeenCalled()
    expect(fetchActivitySets).not.toHaveBeenCalled()
    expect(fetchActivityWorkoutSteps).not.toHaveBeenCalled()
  })

  it('seeds the media and the owner it carried, so the detail page makes no request for them', async () => {
    const photo = {
      id: activityUuid(9),
      activityId: ACTIVITY_ID,
      url: `/media/${ACTIVITY_ID}/${activityUuid(9)}?t=abc`,
      latitude: null,
      longitude: null,
      takenAt: null,
    }
    const jane = { name: 'Jane Runner', avatarUrl: null }
    vi.mocked(fetchActivityDetail).mockResolvedValue({
      ...detail,
      activity: makeActivity({ id: ACTIVITY_ID, userId: userUuid(7), media: [photo] }),
      owner: jane,
    })
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    wrapper?.unmount()

    let media: ReturnType<typeof useActivityMediaQuery> | undefined
    let owner: ReturnType<typeof useActivityOwnerQuery> | undefined
    mountWith(queryClient, () => {
      media = useActivityMediaQuery(ACTIVITY_ID)
      owner = useActivityOwnerQuery(makeActivity({ id: ACTIVITY_ID, userId: userUuid(7) }))
    })
    await flushPromises()

    expect(media?.data.value).toEqual([photo])
    expect(owner?.data.value).toEqual(jane)
    expect(media?.fetchStatus.value).toBe('idle')
    expect(owner?.fetchStatus.value).toBe('idle')
    expect(fetchActivityMedia).not.toHaveBeenCalled()
  })

  it('seeds and reads the media of a viewer who is not signed in too', async () => {
    auth.isAuthenticated = false
    vi.mocked(fetchActivityDetail).mockResolvedValue(detail)
    vi.mocked(fetchActivityMedia).mockResolvedValue([])
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
      useActivityMediaQuery(activityUuid(6))
    })
    await flushPromises()

    expect(queryClient.getQueryData(queryKeys.activities.media(ACTIVITY_ID))).toEqual([])
    expect(fetchActivityMedia).toHaveBeenCalledWith(
      activityUuid(6),
      expect.objectContaining({ authenticated: false }),
    )
  })

  it('seeds the format of the original file it carried, so the download menu makes no request', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, originalFileFormat: 'fit' })
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    wrapper?.unmount()

    let original: ReturnType<typeof useActivityOriginalFileQuery> | undefined
    mountWith(queryClient, () => {
      original = useActivityOriginalFileQuery(ACTIVITY_ID)
    })
    await flushPromises()

    expect(original?.data.value).toBe('fit')
    expect(original?.fetchStatus.value).toBe('idle')
  })

  it('seeds whether the detail is locked, so the page makes no request for it', async () => {
    const detailLock = {
      locked: true,
      days: 45,
      laps: true,
      workout: false,
      lengths: false,
      climbs: false,
      bestEfforts: false,
    }
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, detailLock })
    let lock: ReturnType<typeof useActivityDetailLockQuery> | undefined
    mountWith(new QueryClient(), () => {
      useActivityQuery(ACTIVITY_ID)
      lock = useActivityDetailLockQuery(ACTIVITY_ID)
    })
    await flushPromises()

    expect(lock?.data.value).toEqual(detailLock)
    expect(lock?.fetchStatus.value).toBe('idle')
  })

  it('keeps a hidden owner as null rather than looking it up', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue({
      ...detail,
      activity: makeActivity({ id: ACTIVITY_ID, userId: userUuid(7) }),
    })
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()

    expect(queryClient.getQueryData(queryKeys.activities.owner(userUuid(7)))).toBeNull()
  })

  it('leaves an incomplete collection to its own query, which reads every page', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, laps: null })
    vi.mocked(fetchActivityLaps).mockResolvedValue([lap, lap])
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    expect(queryClient.getQueryData(queryKeys.activities.laps(ACTIVITY_ID))).toBeUndefined()
    wrapper?.unmount()

    let laps: ReturnType<typeof useActivityLapsQuery> | undefined
    mountWith(queryClient, () => {
      laps = useActivityLapsQuery(ACTIVITY_ID, true)
    })
    await flushPromises()

    expect(fetchActivityLaps).toHaveBeenCalledOnce()
    expect(laps?.data.value).toEqual([lap, lap])
  })

  it('seeds the best efforts it carried, so their query makes no request', async () => {
    const effort = mapActivityBestEffort(makeActivityBestEffortDto())
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, bestEfforts: [effort] })
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    wrapper?.unmount()

    let efforts: ReturnType<typeof useActivityBestEffortsQuery> | undefined
    mountWith(queryClient, () => {
      efforts = useActivityBestEffortsQuery(ACTIVITY_ID, true)
    })
    await flushPromises()

    expect(efforts?.data.value).toEqual([effort])
    expect(fetchActivityBestEfforts).not.toHaveBeenCalled()
  })

  it('leaves best efforts that did not arrive in full to their own query', async () => {
    const effort = mapActivityBestEffort(makeActivityBestEffortDto())
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, bestEfforts: null })
    vi.mocked(fetchActivityBestEfforts).mockResolvedValue([effort, effort])
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    expect(
      queryClient.getQueryData(queryKeys.activities.activityBestEfforts(ACTIVITY_ID)),
    ).toBeUndefined()
    wrapper?.unmount()

    let efforts: ReturnType<typeof useActivityBestEffortsQuery> | undefined
    mountWith(queryClient, () => {
      efforts = useActivityBestEffortsQuery(ACTIVITY_ID, true)
    })
    await flushPromises()

    expect(fetchActivityBestEfforts).toHaveBeenCalledOnce()
    expect(efforts?.data.value).toHaveLength(2)
  })

  it('seeds the legs it carried, so the legs query makes no request', async () => {
    const leg = makeActivitySummary({ id: activityUuid(8), parentActivityId: ACTIVITY_ID })
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, legs: [leg] })
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    wrapper?.unmount()

    let legs: ReturnType<typeof useActivityLegsQuery> | undefined
    mountWith(queryClient, () => {
      legs = useActivityLegsQuery(ACTIVITY_ID, true)
    })
    await flushPromises()

    expect(legs?.data.value).toEqual([leg])
    expect(fetchActivityLegs).not.toHaveBeenCalled()
  })

  it('leaves an incomplete legs page to the legs query, which reads every page', async () => {
    const leg = makeActivitySummary({ id: activityUuid(8), parentActivityId: ACTIVITY_ID })
    vi.mocked(fetchActivityDetail).mockResolvedValue({ ...detail, legs: null })
    vi.mocked(fetchActivityLegs).mockResolvedValue([leg, leg])
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()
    expect(queryClient.getQueryData(queryKeys.activities.legs(ACTIVITY_ID))).toBeUndefined()
    wrapper?.unmount()

    let legs: ReturnType<typeof useActivityLegsQuery> | undefined
    mountWith(queryClient, () => {
      legs = useActivityLegsQuery(ACTIVITY_ID, true)
    })
    await flushPromises()

    expect(fetchActivityLegs).toHaveBeenCalledOnce()
    expect(legs?.data.value).toEqual([leg, leg])
  })

  it('does not read the legs until enabled', async () => {
    const queryClient = new QueryClient()
    let legs: ReturnType<typeof useActivityLegsQuery> | undefined
    mountWith(queryClient, () => {
      legs = useActivityLegsQuery(ACTIVITY_ID, false)
    })
    await flushPromises()

    expect(legs?.fetchStatus.value).toBe('idle')
    expect(fetchActivityLegs).not.toHaveBeenCalled()
  })

  it('seeds nothing when there is no activity', async () => {
    vi.mocked(fetchActivityDetail).mockResolvedValue(null)
    const queryClient = new QueryClient()
    mountWith(queryClient, () => {
      useActivityQuery(ACTIVITY_ID)
    })
    await flushPromises()

    expect(queryClient.getQueryData(queryKeys.activities.laps(ACTIVITY_ID))).toBeUndefined()
  })
})
