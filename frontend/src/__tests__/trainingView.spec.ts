import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { formatMediumDate } from '@/utils/datetime'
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

/** Serves the list and effective routes the page reads. */
function serve(items: unknown[], effective: Record<string, unknown>) {
  vi.mocked(apiFetch).mockImplementation((path: string) =>
    Promise.resolve(
      path.startsWith('/training/thresholds/effective')
        ? { date: '2026-03-10', ...effective }
        : { items, next: null },
    ),
  )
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

  it('shows the error state when a read fails', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.error.title'))
  })
})
