import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useUnlinkStravaMutation } from '@/features/integrations/composables/useIntegrations'
import { queryKeys } from '@/services/queryKeys'

type Handler = (event: { message: string; kind?: string; job_id?: string }) => void

const handlers = new Set<Handler>()

vi.mock('@/composables/useRealtime', () => ({
  watchJob: vi.fn<() => void>(),
  useRealtime: () => ({
    on: (_message: string, handler: Handler) => {
      handlers.add(handler)
      return () => handlers.delete(handler)
    },
  }),
}))

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  handlers.clear()
})

/** Mounts the mutation in a component and returns the spy on the client's `invalidateQueries`. */
function mountMutation() {
  const client = new QueryClient()
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  wrapper = mount(
    defineComponent({
      setup() {
        useUnlinkStravaMutation()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } },
  )
  return invalidate
}

/** Delivers a job hint to every handler the mutation registered. */
function announce(kind: string): void {
  for (const handler of handlers) {
    handler({ message: 'JOB_STATUS_CHANGED', kind, job_id: 'x' })
  }
}

describe('useUnlinkStravaMutation', () => {
  it('refreshes the profile when the server announces a Strava disconnect ended', () => {
    const invalidate = mountMutation()

    announce('strava_unlink')

    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.profile.all() })
  })

  it('ignores the end of another kind of job', () => {
    const invalidate = mountMutation()

    announce('strava_gear')

    expect(invalidate).not.toHaveBeenCalled()
  })
})
