import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  useCreateThresholdMutation,
  useDeleteThresholdMutation,
  useUpdateThresholdMutation,
} from '@/features/training/composables/useThresholds'
import {
  createThreshold,
  deleteThreshold,
  updateThreshold,
} from '@/features/training/services/thresholds'
import { queryKeys } from '@/services/queryKeys'

vi.mock('@/features/training/services/thresholds', () => ({
  createThreshold: vi.fn<typeof createThreshold>().mockResolvedValue({} as never),
  updateThreshold: vi.fn<typeof updateThreshold>().mockResolvedValue({} as never),
  deleteThreshold: vi.fn<typeof deleteThreshold>().mockResolvedValue(),
  fetchThresholds: vi.fn<() => void>(),
  fetchEffectiveThresholds: vi.fn<() => void>(),
}))

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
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
