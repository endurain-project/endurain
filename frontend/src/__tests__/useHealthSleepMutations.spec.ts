import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  useCreateSleepEntryMutation,
  useCreateWeightEntryMutation,
  useDeleteSleepEntryMutation,
  useUpdateSleepEntryMutation,
} from '@/features/health/composables/useHealth'
import { queryKeys } from '@/services/queryKeys'

vi.mock('@/features/health/services/health', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    createSleepEntry: vi.fn<() => Promise<unknown>>().mockResolvedValue({}),
    updateSleepEntry: vi.fn<() => Promise<unknown>>().mockResolvedValue({}),
    deleteSleepEntry: vi.fn<() => Promise<void>>().mockResolvedValue(),
    createWeightEntry: vi.fn<() => Promise<unknown>>().mockResolvedValue({}),
  }
})

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

function mountMutation(queryClient: QueryClient, use: () => unknown) {
  let mutation: unknown
  wrapper = mount(
    defineComponent({
      setup() {
        mutation = use()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient }]] } },
  )
  return mutation as { mutateAsync: (v: unknown) => Promise<unknown> }
}

describe('sleep entry mutations', () => {
  it.each([
    ['create', () => useCreateSleepEntryMutation(), {}],
    ['update', () => useUpdateSleepEntryMutation(), { id: 'a', input: {}, version: 1 }],
    ['delete', () => useDeleteSleepEntryMutation(), { id: 'a', version: 1 }],
  ])(
    'invalidates training values, whose resting HR derives from sleep, on %s',
    async (_n, use, vars) => {
      const queryClient = new QueryClient()
      const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')

      await mountMutation(queryClient, use).mutateAsync(vars)
      await flushPromises()

      expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: queryKeys.training.all() })
    },
  )

  it('leaves training values alone for other health zones', async () => {
    const queryClient = new QueryClient()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')

    await mountMutation(queryClient, () => useCreateWeightEntryMutation()).mutateAsync({})
    await flushPromises()

    expect(invalidateQueries).not.toHaveBeenCalledWith({ queryKey: queryKeys.training.all() })
  })
})
