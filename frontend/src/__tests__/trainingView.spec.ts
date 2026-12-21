import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { formatMediumDate, shiftDays, todayIsoDate } from '@/utils/datetime'
import TrainingView from '@/features/training/views/TrainingView.vue'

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
}

/** One local day of the load series. */
function loadDay(date: string, load: number, fitness: number, fatigue: number, form: number) {
  return { date, load, fitness, fatigue, form }
}

/** Serves the list, effective and load routes the page reads. */
function serve(items: unknown[], effective: Record<string, unknown>, days: unknown[] = []) {
  vi.mocked(apiFetch).mockImplementation((path: string) => {
    if (path === '/training/load/settings') {
      return Promise.resolve({ heart_rate_first_sports: [], version: 1 })
    }
    if (path.startsWith('/training/load?')) {
      return Promise.resolve({ start_date: '2026-03-01', end_date: '2026-03-10', days })
    }
    return Promise.resolve(
      path.startsWith('/training/thresholds/effective')
        ? { date: '2026-03-10', ...effective }
        : { items, next: null },
    )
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
  const wrapper = mount(TrainingView, {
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

describe('TrainingView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('labels where each value in use came from', async () => {
    serve([], {
      max_hr: { value: 185, source: 'estimated', as_of: '2026-03-10' },
      resting_hr: { value: 51.5, source: 'measured', as_of: '2026-03-09' },
      ftp: null,
    })

    const text = (await mountView()).text()

    expect(text).toContain('Estimated from your age')
    expect(text).toContain('Measured from sleep')
    expect(text).toContain('Not set')
    expect(text).toContain('51.5')
  })

  it('shows the row that has started, and a later row only when it is the only one', async () => {
    serve(
      [
        { ...base, id: 'a', metric: 'max_hr', value: 180, effective_from: '2000-01-01' },
        { ...base, id: 'b', metric: 'max_hr', value: 190, effective_from: '2999-01-01' },
        { ...base, id: 'c', metric: 'threshold_hr', value: 170, effective_from: '2999-01-01' },
      ],
      {},
    )

    const text = (await mountView()).text()

    expect(text).toContain('180 bpm')
    expect(text).not.toContain('190 bpm')
    expect(text).toContain('170 bpm')
  })

  it('shows a value in use for all sports only for the metrics that can have one', async () => {
    serve(
      [
        {
          ...base,
          id: 'f',
          metric: 'ftp',
          sport: 'bike',
          value: 250,
          effective_from: '2000-01-01',
        },
      ],
      {},
    )

    const text = (await mountView()).text()

    // Max, resting and threshold heart rate can hold a value for all sports; FTP, threshold pace and CSS are
    // recorded per sport, so their value in use is the one each sport shows.
    expect(text.split(i18n.global.t('training.card.inUse')).length - 1).toBe(3)
    expect(text).toContain('250 W')
  })

  it('shows no value in use for all sports when only sports have values, as each sport shows its own', async () => {
    serve(
      [
        {
          ...base,
          id: 'r',
          metric: 'threshold_hr',
          sport: 'run',
          value: 167,
          effective_from: '2000-01-01',
        },
        {
          ...base,
          id: 'b',
          metric: 'threshold_hr',
          sport: 'bike',
          value: 148,
          effective_from: '2000-01-01',
        },
      ],
      { threshold_hr: null },
    )

    const card = (await mountView()).find('section[aria-label="Threshold heart rate"]').text()

    expect(card).not.toContain(i18n.global.t('training.card.inUse'))
    expect(card).not.toContain(i18n.global.t('training.card.notSet'))
    expect(card).toContain('167 bpm')
    expect(card).toContain('148 bpm')
  })

  it('shows a detected value with its activity link and no edit or delete buttons', async () => {
    const activityId = '00000000-0000-4000-8000-000000000009'
    serve(
      [
        {
          ...base,
          id: 'd',
          metric: 'max_hr',
          value: 188,
          effective_from: '2026-03-05',
          source: 'detected',
          activity_id: activityId,
        },
        { ...base, id: 'e', metric: 'max_hr', value: 180, effective_from: '2026-01-01' },
      ],
      { max_hr: { value: 188, source: 'detected', as_of: '2026-03-05' } },
    )
    const wrapper = await mountView()
    const date = formatMediumDate('2026-03-05', 'en')

    expect(wrapper.text()).toContain(i18n.global.t('training.card.detectedSince', { date }))
    await wrapper.get('[aria-label^="Show history"]').trigger('click')

    const link = wrapper.get(
      `a[aria-label="${i18n.global.t('training.card.openActivity', { date })}"]`,
    )
    expect(JSON.parse(link.attributes('data-to')!)).toEqual({
      name: 'activity',
      params: { id: activityId },
    })
    expect(wrapper.text()).toContain(i18n.global.t('training.source.detected'))
    expect(
      wrapper.find(`[aria-label="${i18n.global.t('training.card.edit', { date })}"]`).exists(),
    ).toBe(false)
    expect(
      wrapper.find(`[aria-label="${i18n.global.t('training.card.delete', { date })}"]`).exists(),
    ).toBe(false)

    const enteredDate = formatMediumDate('2026-01-01', 'en')
    expect(
      wrapper
        .find(`[aria-label="${i18n.global.t('training.card.edit', { date: enteredDate })}"]`)
        .exists(),
    ).toBe(true)
    expect(
      wrapper
        .find(`[aria-label="${i18n.global.t('training.card.delete', { date: enteredDate })}"]`)
        .exists(),
    ).toBe(true)
  })

  it('shows only the thresholds, the zones have their own page', async () => {
    serve([], {})

    const text = (await mountView()).text()

    expect(text).not.toContain(i18n.global.t('training.zones.title'))
    expect(vi.mocked(apiFetch).mock.calls.some(([path]) => path.includes('zone-sets'))).toBe(false)
  })

  it('shows the setting for the sports measured by heart rate first', async () => {
    serve([], {})

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-settings"]').exists()).toBe(true)
  })

  it('reads the load series again once a sport is set to heart rate first', async () => {
    serve([], {})
    const wrapper = await mountView()
    const before = loadPaths().length

    await wrapper.get('[data-testid="training-load-settings"] input').setValue(true)
    await flushPromises()

    expect(loadPaths()).toHaveLength(before + 1)
  })

  it('shows the error state when a read fails', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.error.title'))
  })

  it('shows the load summary and both charts above the thresholds', async () => {
    serve([], {}, [
      loadDay('2026-03-09', 80, 20.5, 40.2, -3),
      loadDay('2026-03-10', 0, 19.9, 35.1, 5.5),
    ])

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
    serve([], {}, [loadDay('2026-03-10', 80, 1, 5, 0)])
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
    serve([], {}, [loadDay('2026-03-09', 0, 0, 0, 0), loadDay('2026-03-10', 0, 0, 0, 0)])

    const wrapper = await mountView()

    expect(wrapper.find('[data-testid="training-load-empty"]').text()).toContain(
      i18n.global.t('training.load.empty.title'),
    )
    expect(wrapper.find('[data-testid="training-load-summary"]').exists()).toBe(false)
    expect(wrapper.text()).toContain(i18n.global.t('training.thresholdsTitle'))
  })
})
