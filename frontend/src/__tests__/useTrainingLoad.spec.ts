import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  useActivityTrainingLoadQuery,
  useTrainingLoadQuery,
} from '@/features/training/composables/useTrainingLoad'
import { fetchActivityTrainingLoad, fetchTrainingLoad } from '@/features/training/services/load'
import { queryKeys } from '@/services/queryKeys'

const isAuthenticated = ref(true)

vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/training/services/load', () => ({
  fetchTrainingLoad: vi.fn<typeof fetchTrainingLoad>(),
  fetchActivityTrainingLoad: vi.fn<typeof fetchActivityTrainingLoad>(),
}))

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

beforeEach(() => {
  isAuthenticated.value = true
  vi.mocked(fetchTrainingLoad)
    .mockReset()
    .mockResolvedValue({
      startDate: '2026-03-01',
      endDate: '2026-03-10',
      days: [],
      updating: false,
      lockedDays: 0,
      detailDays: null,
      week: {
        detailLocked: false,
        load: 0,
        changePercent: null,
        previousLoads: [],
      },
      trend: { detailLocked: false, changePercent: null, averageLoad: null },
    })
  vi.mocked(fetchActivityTrainingLoad).mockReset().mockResolvedValue({
    activityId: 'a',
    detailLocked: false,
    load: null,
    intensityFactor: null,
    method: null,
    threshold: null,
    missingThresholds: [],
  })
})

/** Mounts a component that runs `use`, returning the QueryClient it ran against. */
async function run(use: () => unknown): Promise<QueryClient> {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  wrapper = mount(
    defineComponent({
      setup() {
        use()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient }]] } },
  )
  await flushPromises()
  return queryClient
}

describe('useTrainingLoadQuery', () => {
  it('reads the window under its own key and follows the range', async () => {
    const range = ref({ startDate: '2026-03-01' })

    const client = await run(() => useTrainingLoadQuery(range))

    expect(fetchTrainingLoad).toHaveBeenCalledWith({ startDate: '2026-03-01' }, expect.anything())
    expect(client.getQueryData(queryKeys.training.loadSeries('2026-03-01'))).toBeDefined()

    range.value = { startDate: '2026-01-01' }
    await flushPromises()

    expect(fetchTrainingLoad).toHaveBeenLastCalledWith(
      { startDate: '2026-01-01' },
      expect.anything(),
    )
  })

  it('does not read before the user is signed in', async () => {
    isAuthenticated.value = false

    await run(() => useTrainingLoadQuery({ startDate: '2026-03-01' }))

    expect(fetchTrainingLoad).not.toHaveBeenCalled()
  })
})

describe('useActivityTrainingLoadQuery', () => {
  it('reads the load of the activity under its key', async () => {
    const client = await run(() => useActivityTrainingLoadQuery('a', true))

    expect(fetchActivityTrainingLoad).toHaveBeenCalledWith('a', expect.anything())
    expect(client.getQueryData(queryKeys.training.activityLoad('a'))).toBeDefined()
  })

  it.each([
    ['the user is signed out', () => (isAuthenticated.value = false), 'a', true],
    ['the viewer is not the owner', () => undefined, 'a', false],
    ['the id is unknown', () => undefined, null, true],
  ])('does not read when %s', async (_name, setup, id, enabled) => {
    setup()

    await run(() => useActivityTrainingLoadQuery(id, enabled))

    expect(fetchActivityTrainingLoad).not.toHaveBeenCalled()
  })
})

describe('training load keys', () => {
  it('sit under the training prefix and the load prefix', () => {
    expect(queryKeys.training.loadSeries('a').slice(0, 2)).toEqual(queryKeys.training.loads())
    expect(queryKeys.training.activityLoad('x').slice(0, 2)).toEqual(queryKeys.training.loads())
    expect(queryKeys.training.activityLoads('a', 'b').slice(0, 2)).toEqual(
      queryKeys.training.loads(),
    )
    expect(queryKeys.training.loads()[0]).toBe(queryKeys.training.all()[0])
  })
})
