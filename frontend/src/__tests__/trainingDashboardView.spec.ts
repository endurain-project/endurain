import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { shiftDays, todayIsoDate } from '@/utils/datetime'
import TrainingDashboardView from '@/features/training/views/TrainingDashboardView.vue'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/composables/useMetricChart', () => ({ useMetricChart: vi.fn<() => void>() }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ units: 'metric' }) }),
}))

vi.mock('vue-router', () => ({
  RouterLink: {
    props: ['to'],
    template: '<a :data-to="JSON.stringify(to)"><slot /></a>',
  },
}))

const base = {
  source: 'entered',
  activity_id: null,
  user_id: '00000000-0000-4000-8000-000000000007',
  version: 1,
  sport: null,
  effective_from: '2024-01-01',
}

/** A value detected for a sport from one of its activities. */
function detected(sport: string, value: number, metric = 'threshold_hr') {
  return {
    ...base,
    id: `${metric}-${sport}`,
    metric,
    sport,
    value,
    source: 'detected',
    activity_id: '00000000-0000-4000-8000-000000000009',
  }
}

/** A value in force today, as the effective route answers it. */
function inForce(value: number, source = 'detected') {
  return { value, source, as_of: '2024-01-01' }
}

/** The week and the trend of an athlete without any load. */
const week = {
  detail_locked: false,
  load: 0,
  change_percent: null,
  previous_loads: [],
}
const trend = { detail_locked: false, change_percent: null, average_load: null }

/** One local day of the load series. */
function loadDay(date: string, load: number, fitness: number, fatigue: number, form: number) {
  return { date, load, by_type: [], fitness, fatigue, form }
}

/** Serves every route the page reads; `bySport` answers the effective route of a sport. */
function serve(
  items: unknown[],
  effective: Record<string, unknown>,
  bySport: Record<string, () => Promise<unknown>> = {},
  days: unknown[] = [],
  recent: { week: unknown; trend: unknown } = { week, trend },
) {
  vi.mocked(apiFetch).mockImplementation((path: string) => {
    if (path.startsWith('/training/load?')) {
      return Promise.resolve({
        start_date: '2026-03-01',
        end_date: '2026-03-10',
        days,
        updating: false,
        locked_through: null,
        detail_days: null,
        ...recent,
      })
    }
    if (path.startsWith('/training/thresholds/effective?')) {
      const sport = new URLSearchParams(path.split('?')[1]).get('sport') ?? ''
      return bySport[sport]?.() ?? Promise.reject(new Error(`unexpected read of ${path}`))
    }
    if (path === '/training/thresholds/effective') {
      return Promise.resolve({ date: '2026-03-10', ...effective })
    }
    if (path.startsWith('/training/thresholds')) {
      return Promise.resolve({ items, next: null })
    }
    return Promise.reject(new Error(`unexpected read of ${path}`))
  })
}

/** The paths the page asked the given route for. */
function pathsStartingWith(prefix: string): string[] {
  return vi
    .mocked(apiFetch)
    .mock.calls.map((call) => call[0] as string)
    .filter((path) => path.startsWith(prefix))
}

async function mountView() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(TrainingDashboardView, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
    },
  })
  await flushPromises()
  return wrapper
}

describe('TrainingDashboardView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows today’s load and its curve over the last three months, without the daily load', async () => {
    serve([], {}, {}, [
      loadDay('2026-03-09', 80, 20.5, 40.2, -3),
      loadDay('2026-03-10', 0, 19.9, 35.1, 5.5),
    ])

    const wrapper = await mountView()

    const summary = wrapper.find('[data-testid="training-load-summary"]').text()
    expect(summary).toContain('19.9')
    expect(summary).toContain('+5.5')
    expect(wrapper.text()).toContain(i18n.global.t('training.load.curveTitle'))
    expect(wrapper.text()).not.toContain(i18n.global.t('training.load.dailyTitle'))
    const loads = pathsStartingWith('/training/load?')
    expect(loads).toHaveLength(1)
    expect(new URLSearchParams(loads[0]!.split('?')[1]).get('start_date')).toBe(
      shiftDays(todayIsoDate(), -89),
    )
  })

  it('leaves the last 7 days and the 4-week trend to the training load page', async () => {
    serve([], {}, {}, [loadDay('2026-03-10', 80, 20.5, 40.2, -3)], {
      week: {
        detail_locked: false,
        load: 312.4,
        change_percent: 8.3,
        previous_loads: [241, 330.5],
      },
      trend: { detail_locked: false, change_percent: 5.1, average_load: 42.4 },
    })

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="training-load-recent"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Last 7 days')
    expect(wrapper.text()).not.toContain('4-week trend')
  })

  it('shows each threshold in use today for all sports, and not set when none is known', async () => {
    serve([], {
      max_hr: { value: 185, source: 'estimated', as_of: '2026-03-10' },
      resting_hr: { value: 51.5, source: 'measured', as_of: '2026-03-09' },
    })

    const wrapper = await mountView()

    const maxHr = wrapper.get('[data-testid="dashboard-threshold-max_hr"]').text()
    expect(maxHr).toContain(i18n.global.t('training.allSports'))
    expect(maxHr).toContain('185 bpm')
    expect(wrapper.get('[data-testid="dashboard-threshold-resting_hr"]').text()).toContain(
      '51.5 bpm',
    )
    expect(wrapper.get('[data-testid="dashboard-threshold-ftp"]').text()).toContain(
      i18n.global.t('training.card.notSet'),
    )
    expect(pathsStartingWith('/training/thresholds/effective?')).toEqual([])
  })

  it('shows the value in use today of each sport with values of its own', async () => {
    serve(
      [detected('run', 170), detected('bike', 250, 'ftp')],
      {},
      {
        run: () => Promise.resolve({ date: '2026-03-10', threshold_hr: inForce(168) }),
        bike: () => Promise.resolve({ date: '2026-03-10', ftp: inForce(250) }),
      },
    )

    const wrapper = await mountView()

    const thresholdHr = wrapper.get('[data-testid="dashboard-threshold-threshold_hr"]').text()
    expect(thresholdHr).toContain(i18n.global.t('training.sports.run'))
    expect(thresholdHr).toContain('168 bpm')
    expect(thresholdHr).not.toContain('170 bpm')
    expect(thresholdHr).not.toContain(i18n.global.t('training.allSports'))
    const ftp = wrapper.get('[data-testid="dashboard-threshold-ftp"]').text()
    expect(ftp).toContain(i18n.global.t('training.sports.bike'))
    expect(ftp).toContain('250 W')
    expect(ftp).not.toContain(i18n.global.t('training.sports.run'))
    expect(
      pathsStartingWith('/training/thresholds/effective?').map((path) =>
        new URLSearchParams(path.split('?')[1]).get('sport'),
      ),
    ).toEqual(['run', 'bike'])
  })

  it('shows a sport’s recorded value when its read of today’s value fails', async () => {
    serve([detected('run', 170)], {}, { run: () => Promise.reject(new Error('boom')) })

    const wrapper = await mountView()

    expect(wrapper.get('[data-testid="dashboard-threshold-threshold_hr"]').text()).toContain(
      '170 bpm',
    )
    expect(wrapper.text()).not.toContain(i18n.global.t('training.error.title'))
  })

  it('links to the load and the thresholds pages', async () => {
    serve([], {})

    const wrapper = await mountView()

    const targets = wrapper.findAll('a').map((link) => JSON.parse(link.attributes('data-to')!))
    expect(targets).toEqual([{ name: 'training-load' }, { name: 'training-thresholds' }])
  })

  it('shows the error state when the thresholds fail to load', async () => {
    vi.mocked(apiFetch).mockImplementation((path: string) =>
      path.startsWith('/training/load?')
        ? Promise.resolve({
            start_date: '2026-03-01',
            end_date: '2026-03-10',
            days: [],
            week,
            trend,
          })
        : Promise.reject(new Error('boom')),
    )

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.error.title'))
    expect(wrapper.find('[data-testid="training-load-empty"]').exists()).toBe(true)
  })
})
