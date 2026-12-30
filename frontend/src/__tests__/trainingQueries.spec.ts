import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { defineComponent, h, ref, type Ref } from 'vue'

import type { TrainingSport } from '@/features/training/types'

import { apiFetch } from '@/services/http'
import { useEffectiveThresholdsQuery } from '@/features/training/composables/useThresholds'
import { useEffectiveZonesQuery } from '@/features/training/composables/useZones'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

const RETRY_DELAY_MS = 20

/** The sport of each effective-values request, `all` for none, in call order. */
function requestedSports(): string[] {
  return vi
    .mocked(apiFetch)
    .mock.calls.map(([path]) => new URL(path, 'http://x').searchParams.get('sport') ?? 'all')
}

describe.each([
  ['effective zones', useEffectiveZonesQuery],
  ['effective thresholds', useEffectiveThresholdsQuery],
] as const)('the %s query', (_name, useQueryUnderTest) => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('retries the sport of its key, not the sport a sharing card moved to', async () => {
    let calls = 0
    vi.mocked(apiFetch).mockImplementation(() => {
      calls += 1
      return calls === 1
        ? Promise.reject(new Error('flaky'))
        : Promise.resolve({ date: '2026-03-10' })
    })
    const client = new QueryClient({
      defaultOptions: { queries: { retry: 1, retryDelay: RETRY_DELAY_MS } },
    })
    const watcher = (sport: Ref<TrainingSport | null>) =>
      defineComponent({
        setup() {
          useQueryUnderTest(sport)
          return () => h('div')
        },
      })
    const staying = ref<TrainingSport | null>('run')
    const moving = ref<TrainingSport | null>('run')

    // Both cards watch the run key; the moving card is the last to set its options.
    mount(watcher(staying), { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } })
    mount(watcher(moving), { global: { plugins: [[VueQueryPlugin, { queryClient: client }]] } })
    await flushPromises()
    moving.value = 'bike'
    await flushPromises()
    await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS * 5))
    await flushPromises()

    expect(requestedSports().filter((sport) => sport === 'run')).toHaveLength(2)
    expect(requestedSports().filter((sport) => sport === 'bike')).toHaveLength(1)
  })
})
