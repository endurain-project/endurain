import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref, toValue, type Component } from 'vue'

import type { ChartLockedDays } from '@/composables/useChartProvider'
import type { HealthInterval } from '@/features/health/types'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import HealthFastingView from '@/features/health/views/HealthFastingView.vue'
import HealthHrvView from '@/features/health/views/HealthHrvView.vue'
import HealthPoopView from '@/features/health/views/HealthPoopView.vue'
import HealthRestingHeartRateView from '@/features/health/views/HealthRestingHeartRateView.vue'
import HealthSleepView from '@/features/health/views/HealthSleepView.vue'
import HealthStepsView from '@/features/health/views/HealthStepsView.vue'
import HealthWaterView from '@/features/health/views/HealthWaterView.vue'
import HealthWeightView from '@/features/health/views/HealthWeightView.vue'
import { useMetricChart } from '@/composables/useMetricChart'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/config/composables/useRecordsPerPage', () => ({
  useRecordsPerPage: () => ({ recordsPerPage: ref(1) }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ success: vi.fn<() => void>(), error: vi.fn<() => void>() }),
}))
vi.mock('@/composables/useChartProvider', () => ({
  useChartProvider: () => ({ isAvailable: true }),
}))
vi.mock('@/composables/useMetricChart', () => ({
  useMetricChart: vi.fn<typeof useMetricChart>(),
}))

const note = '[data-testid="health-detail-days"]'
const served = 'Health data is available for the last 30 days'

/** The limit `GET /profile/limits` answers, or the error it fails with. */
let healthDetailDays: number | null | Error
/** How many days with steps are served. */
let total: number

const stepsRecord = {
  id: 'r1',
  user_id: 'u1',
  data_source_id: 'd1',
  version: 1,
  updated_at: '2026-10-30T12:00:00Z',
  date: '2026-10-30',
  steps: 900,
  source: 'manual',
}

/** What the chart the view last drew says about the days that are not served. */
function locked(): ChartLockedDays | undefined {
  return toValue(vi.mocked(useMetricChart).mock.lastCall![0]).locked
}

async function mountView(view: Component, interval: HealthInterval) {
  const wrapper = mount(view, {
    global: {
      plugins: [
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs: { RouterLink: true },
    },
  })
  await wrapper.get('select').setValue(interval)
  await flushPromises()
  return wrapper
}

describe('how far back health data is served', () => {
  beforeEach(() => {
    healthDetailDays = 30
    total = 2
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation((path: string) => {
      if (path === '/profile/limits') {
        return (
          healthDetailDays instanceof Error
            ? Promise.reject(healthDetailDays)
            : Promise.resolve({
                activity_detail_days: 7,
                health_detail_days: healthDetailDays,
                media_quota_bytes: null,
                media_used_bytes: 0,
                bulk_import_allowed: true,
              })
        ) as never
      }
      if (path.startsWith('/health/steps/days')) {
        const items = total > 0 ? [{ date: '2026-10-30', records: [stepsRecord] }] : []
        return Promise.resolve({ items, total }) as never
      }
      if (path.startsWith('/health/steps/chart')) {
        const points = total > 0 ? [{ date: '2026-10-30', value: 900 }] : []
        return Promise.resolve({ bucket: 'day', points }) as never
      }
      return Promise.resolve({ items: [], points: [], total: 0, next: null }) as never
    })
  })

  it.each([
    ['last_90_days', 60 / 91],
    ['last_year', 335 / 366],
    ['all_time', 1],
  ] as const)(
    'gives the days of %s that are left out their share of the chart',
    async (interval, share) => {
      const wrapper = await mountView(HealthStepsView, interval)

      expect(locked()).toEqual({ share: expect.closeTo(share), message: served })
      // The chart shows it; a screen reader cannot read it there.
      expect(wrapper.get(note).text()).toBe(served)
      expect(wrapper.get(note).classes()).toContain('sr-only')
    },
  )

  it.each(['last_7_days', 'last_30_days'] as const)(
    'says nothing for %s, which is served as a whole',
    async (interval) => {
      const wrapper = await mountView(HealthStepsView, interval)

      expect(wrapper.find('ul > li').exists()).toBe(true)
      expect(locked()).toBeUndefined()
      expect(wrapper.find(note).exists()).toBe(false)
    },
  )

  it.each([null, new HttpError(500, 'Server error')])(
    'says nothing without a known limit (%s)',
    async (limit) => {
      healthDetailDays = limit
      const wrapper = await mountView(HealthStepsView, 'all_time')

      expect(wrapper.find('ul > li').exists()).toBe(true)
      expect(locked()).toBeUndefined()
      expect(wrapper.find(note).exists()).toBe(false)
    },
  )

  it('ends the list with the line on its last page only', async () => {
    const wrapper = await mountView(HealthStepsView, 'all_time')
    expect(wrapper.findAll(note)).toHaveLength(1)

    await wrapper.get('[aria-label="Go to page 2"], [aria-label="Page 2"]').trigger('click')
    await flushPromises()

    const lines = wrapper.findAll(note)
    expect(lines).toHaveLength(2)
    expect(wrapper.get('ul').element.nextElementSibling).toBe(lines[1]!.element)
  })

  it.each([
    HealthFastingView,
    HealthHrvView,
    HealthPoopView,
    HealthRestingHeartRateView,
    HealthSleepView,
    HealthStepsView,
    HealthWaterView,
    HealthWeightView,
  ])('does not say that there is nothing when older records may exist', async (view) => {
    total = 0
    const wrapper = await mountView(view, 'all_time')

    const empty = wrapper.get('[data-slot="empty-state"]').text()
    expect(empty).toContain('No records in the last 30 days')
    expect(empty).toContain(served)
    expect(empty).not.toContain('yet')
  })

  it('keeps the usual empty text for an interval that is served as a whole', async () => {
    total = 0
    const wrapper = await mountView(HealthStepsView, 'last_30_days')

    expect(wrapper.get('[data-slot="empty-state"]').text()).toContain('No steps entries yet')
  })
})
