import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { Schemas } from '@/types'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import HealthStepsView from '@/features/health/views/HealthStepsView.vue'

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
  useRecordsPerPage: () => ({ recordsPerPage: ref(10) }),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ success: vi.fn<() => void>(), error: vi.fn<() => void>() }),
}))

const GARMIN = '00000000-0000-4000-8000-0000000000d1'
const CLIENT = '00000000-0000-4000-8000-0000000000d2'

function record(
  id: string,
  dataSourceId: string,
  source: Schemas['HealthStepsRead']['source'],
): Schemas['HealthStepsRead'] {
  return {
    id,
    user_id: '00000000-0000-4000-8000-000000000009',
    data_source_id: dataSourceId,
    version: 1,
    updated_at: '2026-10-30T12:00:00Z',
    date: '2026-10-30',
    steps: 900,
    source,
  }
}

function dataSource(id: string, kind: Schemas['DataSourceKind']): Schemas['HealthDataSourceRead'] {
  return {
    id,
    kind,
    provider: kind === 'provider' ? 'garmin' : null,
    name: null,
    api_key_id: null,
    app_id: null,
    app_name: null,
    origin_app: null,
    origin_name: null,
    version: 1,
    created_at: '2026-10-05T12:00:00Z',
    updated_at: '2026-10-05T12:00:00Z',
  }
}

let days: Schemas['HealthDayRead_HealthStepsRead_'][] | Error

async function mountView() {
  const wrapper = mount(HealthStepsView, {
    global: {
      plugins: [
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
    },
  })
  await flushPromises()
  return wrapper
}

describe('HealthStepsView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation((path: string) => {
      if (path.startsWith('/health/steps/days')) {
        return (
          days instanceof Error
            ? Promise.reject(days)
            : Promise.resolve({ items: days, total: days.length })
        ) as never
      }
      if (path.startsWith('/health/data-sources')) {
        const items = [dataSource(GARMIN, 'provider'), dataSource(CLIENT, 'client')]
        return Promise.resolve({ items, next: null }) as never
      }
      if (path.startsWith('/health/steps/chart')) {
        return Promise.resolve({ bucket: 'day', points: [] }) as never
      }
      return Promise.resolve({ items: [], next: null }) as never
    })
  })

  it('lists one row per day with the name of the source used', async () => {
    days = [
      {
        date: '2026-10-30',
        records: [record('r1', GARMIN, 'garmin'), record('r2', CLIENT, 'client')],
      },
      { date: '2026-10-29', records: [record('r3', CLIENT, 'client')] },
    ]
    const wrapper = await mountView()

    const rows = wrapper.findAll('ul > li').map((row) => row.text())
    expect(rows).toHaveLength(2)
    expect(rows[0]).toContain('Garmin Connect')
    expect(rows[0]).toContain('2 sources')
    expect(rows[1]).toContain('Unnamed source')
  })

  it('shows the empty state without days', async () => {
    days = []
    const wrapper = await mountView()

    expect(wrapper.text()).toContain('No steps entries yet')
  })

  it('shows the error state when the days cannot be read', async () => {
    days = new HttpError(500, 'Server error')
    const wrapper = await mountView()

    expect(wrapper.text()).toContain("Couldn't load your steps history")
  })
})
