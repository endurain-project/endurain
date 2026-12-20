import { defineComponent, h, ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  useCreateThresholdMutation,
  useDeleteThresholdMutation,
  useEffectiveThresholdsQuery,
  useUpdateThresholdMutation,
} from '@/features/training/composables/useThresholds'
import {
  createThreshold,
  deleteThreshold,
  fetchEffectiveThresholds,
  updateThreshold,
} from '@/features/training/services/thresholds'
import { queryKeys } from '@/services/queryKeys'

const isAuthenticated = ref(true)

vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/training/services/thresholds', () => ({
  createThreshold: vi.fn<typeof createThreshold>().mockResolvedValue({} as never),
  updateThreshold: vi.fn<typeof updateThreshold>().mockResolvedValue({} as never),
  deleteThreshold: vi.fn<typeof deleteThreshold>().mockResolvedValue(),
  fetchThresholds: vi.fn<() => void>(),
  fetchEffectiveThresholds: vi.fn<typeof fetchEffectiveThresholds>().mockResolvedValue({} as never),
}))

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

beforeEach(() => {
  isAuthenticated.value = true
  vi.mocked(fetchEffectiveThresholds).mockClear()
})

function mountMutation(queryClient: QueryClient, useMutation: () => unknown) {
  let mutation: unknown
  wrapper = mount(
    defineComponent({
      setup() {
        mutation = useMutation()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient }]] } },
  )
  return mutation as { mutateAsync: (variables: unknown) => Promise<unknown> }
}

describe('threshold mutations', () => {
  it.each([
    ['create', () => useCreateThresholdMutation(), {}],
    ['update', () => useUpdateThresholdMutation(), { id: 'a', edit: {}, version: 1 }],
    ['delete', () => useDeleteThresholdMutation(), { id: 'a', version: 1 }],
  ])(
    'invalidates activities, whose zones derive from the thresholds, on %s',
    async (_n, use, vars) => {
      const queryClient = new QueryClient()
      const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')
      const mutation = mountMutation(queryClient, use) as {
        mutateAsync: (v: unknown) => Promise<unknown>
      }

      await mutation.mutateAsync(vars)
      await flushPromises()

      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: queryKeys.activities.all() })
    },
  )
})

describe('useEffectiveThresholdsQuery', () => {
  it('reads a sport apart from the values for all sports', async () => {
    const queryClient = new QueryClient()
    mountMutation(queryClient, () => [
      useEffectiveThresholdsQuery(),
      useEffectiveThresholdsQuery('run'),
    ])
    await flushPromises()

    const sports = vi.mocked(fetchEffectiveThresholds).mock.calls.map(([, sport]) => sport)
    expect(sports).toEqual([null, 'run'])
  })

  it('reads nothing until the values are needed and the user is signed in', async () => {
    const needed = ref(true)
    isAuthenticated.value = false
    mountMutation(new QueryClient(), () => useEffectiveThresholdsQuery('run', needed))
    await flushPromises()
    expect(fetchEffectiveThresholds).not.toHaveBeenCalled()

    needed.value = false
    isAuthenticated.value = true
    await flushPromises()
    expect(fetchEffectiveThresholds).not.toHaveBeenCalled()

    needed.value = true
    await flushPromises()
    expect(fetchEffectiveThresholds).toHaveBeenCalledTimes(1)
  })

  it('reads the values of a sport again after a threshold changed', async () => {
    const mutation = mountMutation(new QueryClient(), () => {
      useEffectiveThresholdsQuery('run')
      return useCreateThresholdMutation()
    })
    await flushPromises()
    vi.mocked(fetchEffectiveThresholds).mockClear()

    await mutation.mutateAsync({})
    await flushPromises()

    expect(vi.mocked(fetchEffectiveThresholds).mock.calls.map(([, sport]) => sport)).toEqual([
      'run',
    ])
  })
})
