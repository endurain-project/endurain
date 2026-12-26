import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { Schemas } from '@/types'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import HealthHrvChart from '@/features/health/components/HealthHrvChart.vue'
import HealthHrvView from '@/features/health/views/HealthHrvView.vue'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/config/composables/useRecordsPerPage', () => ({
  useRecordsPerPage: () => ({ recordsPerPage: ref(25) }),
}))
vi.mock('@/composables/useChartProvider', () => ({
  useChartProvider: () => ({ isAvailable: true }),
}))
vi.mock('@/composables/useMetricChart', () => ({ useMetricChart: vi.fn<() => void>() }))

function night(overrides: Partial<Schemas['HealthSleepListItem']>): Schemas['HealthSleepListItem'] {
  return {
    id: '00000000-0000-4000-8000-000000000005',
    has_sleep_stages: false,
    user_id: '00000000-0000-4000-8000-000000000009',
    data_source_id: '00000000-0000-4000-8000-0000000000d1',
    version: 1,
    updated_at: '2026-06-25T12:00:00Z',
    date: '2026-06-25',
    source: 'garmin',
    ...overrides,
  }
}

/** The days served, or the error every read of them fails with. */
let days: Schemas['HealthDayRead_HealthSleepListItem_'][] | Error
/** The chart's points, or the error the read of them fails with. */
let points: Schemas['HealthChartPoint'][] | Error

function answer<Value>(value: Value | Error): Promise<never> {
  return (value instanceof Error ? Promise.reject(value) : Promise.resolve(value)) as Promise<never>
}

async function mountView() {
  const wrapper = mount(HealthHrvView, {
    global: {
      plugins: [
        i18n,
        authedPinia(),
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs: { RouterLink: true },
    },
  })
  await flushPromises()
  return wrapper
}

/** The paths read so far. */
function requested(): string[] {
  return vi.mocked(apiFetch).mock.calls.map(([path]) => path)
}

describe('HealthHrvView', () => {
  beforeEach(() => {
    days = [
      {
        date: '2026-06-25',
        records: [
          night({ overnight_hrv_ms: 48.5, hrv_status: 'BALANCED' }),
          night({
            id: '00000000-0000-4000-8000-000000000006',
            overnight_hrv_ms: 70,
            source: 'manual',
          }),
        ],
      },
      {
        date: '2026-06-24',
        records: [night({ id: '00000000-0000-4000-8000-000000000007', overnight_hrv_ms: 52 })],
      },
    ]
    points = [{ date: '2026-06-25', value: 48.5 }]
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation((path: string) => {
      if (path.startsWith('/health/sleep/days')) {
        return answer(days instanceof Error ? days : { items: days, total: days.length })
      }
      if (path.startsWith('/health/sleep/chart/overnight-hrv')) {
        return answer(points instanceof Error ? points : { bucket: 'day', points })
      }
      if (path === '/profile/limits') return answer({ health_detail_days: null })
      return answer([])
    })
  })

  it('lists the night used for each day, with the status its source gives', async () => {
    const rows = (await mountView()).findAll('ul > li')

    expect(rows).toHaveLength(2)
    expect(rows[0]!.text()).toContain('48.5 ms')
    expect(rows[0]!.text()).toContain('Balanced')
    expect(rows[0]!.text()).toContain('Jun 25, 2026')
    expect(rows[1]!.text()).toContain('52 ms')
    expect(rows[1]!.text()).not.toContain('Balanced')
  })

  it('charts the interval and reads both again when it changes', async () => {
    const wrapper = await mountView()
    expect(wrapper.getComponent(HealthHrvChart).props('series').points).toEqual(points)

    await wrapper.get('select').setValue('last_year')
    await flushPromises()

    expect(requested()).toContain('/health/sleep/chart/overnight-hrv?interval=last_year')
    expect(requested()).toContain(
      '/health/sleep/days?page_number=1&num_records=25&interval=last_year&has_overnight_hrv=true',
    )
  })

  it('says that there is no HRV yet, without a chart', async () => {
    days = []
    points = []

    const wrapper = await mountView()

    expect(wrapper.get('[data-slot="empty-state"]').text()).toContain('No HRV data yet')
    expect(wrapper.findComponent(HealthHrvChart).exists()).toBe(false)
  })

  it('says when the history and the chart cannot be loaded', async () => {
    days = new HttpError(500, 'Server error')
    points = new HttpError(500, 'Server error')

    const text = (await mountView()).text()

    expect(text).toContain("Couldn't load your HRV history")
    expect(text).toContain(i18n.global.t('health.chartError'))
  })
})
