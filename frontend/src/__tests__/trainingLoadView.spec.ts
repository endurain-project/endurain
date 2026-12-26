import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref, toValue } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { shiftDays, todayIsoDate } from '@/utils/datetime'
import TrainingLoadView from '@/features/training/views/TrainingLoadView.vue'
import { LOAD_UPDATING_POLL_MS } from '@/features/training/constants'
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
vi.mock('@/composables/useMetricChart', () => ({
  useMetricChart: vi.fn<typeof useMetricChart>(),
}))

/** One local day of the load series. */
function loadDay(date: string, load: number, fitness: number, fatigue: number, form: number) {
  return { date, load, fitness, fatigue, form }
}

/** The members that say how much of the window is left out; none of it unless a test says so. */
const open = { locked_through: null, detail_days: null }

/**
 * Serves the load series and the load settings the page reads. The series says it is updating for the first
 * `updatingReads` reads.
 */
function serve(days: unknown[] = [], updatingReads = 0, locked: object = open) {
  let reads = 0
  vi.mocked(apiFetch).mockImplementation((path: string) => {
    if (path === '/training/load/settings') {
      return Promise.resolve({ heart_rate_first_sports: [], version: 1 })
    }
    if (path.startsWith('/training/load?')) {
      reads += 1
      const updating = reads <= updatingReads
      return Promise.resolve({
        start_date: '2026-03-01',
        end_date: '2026-03-10',
        days,
        updating,
        ...locked,
      })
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

/** What each chart on the page says about the days that are not served. */
function locked() {
  return vi.mocked(useMetricChart).mock.calls.map(([render]) => toValue(render).locked)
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

  it('says how far back the days go in both charts, and once for a screen reader', async () => {
    serve(
      [loadDay('2026-03-09', 80, 20.5, 40.2, -3), loadDay('2026-03-10', 0, 19.9, 35.1, 5.5)],
      0,
      {
        locked_through: '2026-03-08',
        detail_days: 1,
      },
    )

    const wrapper = await mountView()

    const messages = wrapper.findAll('[data-testid="training-load-locked"]')
    expect(messages.map((message) => message.text())).toEqual([
      'Detail is available for the last 1 day',
    ])
    const message = 'Detail is available for the last 1 day'
    expect(locked()).toEqual([
      { share: 8 / 10, message },
      { share: 8 / 10, message },
    ])
    expect(messages[0]!.classes()).toContain('sr-only')
    expect(wrapper.find('[data-testid="training-load-summary"]').text()).toContain('19.9')
  })

  it('does not say there is no training load when only the days it is given are zero', async () => {
    serve([loadDay('2026-03-10', 0, 0, 0, 0)], 0, { locked_through: '2026-03-09', detail_days: 30 })

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-empty"]').exists()).toBe(false)
    expect(locked().map((days) => days?.share)).toEqual([9 / 10, 9 / 10])
  })

  it('says the series is updating while its days are recomputed', async () => {
    serve([loadDay('2026-03-10', 80, 1, 5, 0)], 1)

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-updating"]').text()).toBe(
      i18n.global.t('training.load.updating'),
    )
    expect(wrapper.find('[data-testid="training-load-summary"]').exists()).toBe(true)
  })

  it('says nothing of an update when the days are current', async () => {
    serve([loadDay('2026-03-10', 80, 1, 5, 0)])

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-updating"]').exists()).toBe(false)
  })

  it('reads the series again while it is updating, and stops once it is current', async () => {
    vi.useFakeTimers()
    try {
      serve([loadDay('2026-03-10', 80, 1, 5, 0)], 1)
      const wrapper = await mountView()
      expect(loadPaths()).toHaveLength(1)

      await vi.advanceTimersByTimeAsync(LOAD_UPDATING_POLL_MS)
      await flushPromises()
      expect(loadPaths()).toHaveLength(2)
      expect(wrapper.find('[data-testid="training-load-updating"]').exists()).toBe(false)

      await vi.advanceTimersByTimeAsync(LOAD_UPDATING_POLL_MS * 3)
      expect(loadPaths()).toHaveLength(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the error state when the series fails to load', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.load.error.title'))
  })
})
