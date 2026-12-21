import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { shiftDays, todayIsoDate } from '@/utils/datetime'
import TrainingLoadView from '@/features/training/views/TrainingLoadView.vue'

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

/** One local day of the load series. */
function loadDay(date: string, load: number, fitness: number, fatigue: number, form: number) {
  return { date, load, fitness, fatigue, form }
}

/** Serves the load series and the load settings the page reads. */
function serve(days: unknown[] = []) {
  vi.mocked(apiFetch).mockImplementation((path: string) => {
    if (path === '/training/load/settings') {
      return Promise.resolve({ heart_rate_first_sports: [], version: 1 })
    }
    if (path.startsWith('/training/load?')) {
      return Promise.resolve({ start_date: '2026-03-01', end_date: '2026-03-10', days })
    }
    return Promise.reject(new Error(`unexpected read of ${path}`))
  })
}

/** The paths the page asked the load series route for. */
function loadPaths(): string[] {
  return vi
    .mocked(apiFetch)
    .mock.calls.map((call) => call[0] as string)
    .filter((path) => path.startsWith('/training/load?'))
}

async function mountView() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(TrainingLoadView, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
    },
  })
  await flushPromises()
  return wrapper
}

describe('TrainingLoadView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows the setting for the sports measured by heart rate first', async () => {
    serve()

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-settings"]').exists()).toBe(true)
  })

  it('reads the load series again once a sport is set to heart rate first', async () => {
    serve()
    const wrapper = await mountView()
    const before = loadPaths().length

    await wrapper.get('[data-testid="training-load-settings"] input').setValue(true)
    await flushPromises()

    expect(loadPaths()).toHaveLength(before + 1)
  })

  it('shows the load summary and both charts', async () => {
    serve([loadDay('2026-03-09', 80, 20.5, 40.2, -3), loadDay('2026-03-10', 0, 19.9, 35.1, 5.5)])

    const wrapper = await mountView()

    const summary = wrapper.find('[data-testid="training-load-summary"]').text()
    expect(summary).toContain('19.9')
    expect(summary).toContain('35.1')
    expect(summary).toContain('+5.5')
    expect(wrapper.text()).toContain(i18n.global.t('training.load.curveTitle'))
    expect(wrapper.text()).toContain(i18n.global.t('training.load.dailyTitle'))
    expect(wrapper.find('[data-testid="training-load-empty"]').exists()).toBe(false)
  })

  it('reads three months ending today, and another window when the range changes', async () => {
    serve([loadDay('2026-03-10', 80, 1, 5, 0)])
    const wrapper = await mountView()

    const first = loadPaths()
    expect(first).toHaveLength(1)
    const query = new URLSearchParams(first[0]!.split('?')[1])
    expect(query.has('end_date')).toBe(false)
    expect(query.get('start_date')).toBe(shiftDays(todayIsoDate(), -89))

    const triggers = wrapper.findAll('[data-testid="load-range"] [role="tab"]')
    expect(triggers).toHaveLength(3)
    await triggers[2]!.trigger('mousedown')
    await triggers[2]!.trigger('click')
    await flushPromises()

    const next = loadPaths()
    expect(next).toHaveLength(2)
    expect(new URLSearchParams(next[1]!.split('?')[1]).get('start_date')).toBe(
      shiftDays(todayIsoDate(), -364),
    )
  })

  it('points at the thresholds when every day is zero', async () => {
    serve([loadDay('2026-03-09', 0, 0, 0, 0), loadDay('2026-03-10', 0, 0, 0, 0)])

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-empty"]').text()).toContain(
      i18n.global.t('training.load.empty.title'),
    )
    expect(wrapper.find('[data-testid="training-load-summary"]').exists()).toBe(false)
  })

  it('shows the error state when the series fails to load', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.load.error.title'))
  })
})
