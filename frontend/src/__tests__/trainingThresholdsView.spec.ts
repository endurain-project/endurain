import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { formatMediumDate } from '@/utils/datetime'
import TrainingThresholdsView from '@/features/training/views/TrainingThresholdsView.vue'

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

/** Serves the list and effective routes the page reads; `bySport` answers the effective route of a sport. */
function serve(
  items: unknown[],
  effective: Record<string, unknown>,
  bySport: Record<string, () => Promise<unknown>> = {},
) {
  vi.mocked(apiFetch).mockImplementation((path: string) => {
    if (path.startsWith('/training/thresholds/effective?')) {
      const sport = new URLSearchParams(path.split('?')[1]).get('sport') ?? ''
      return bySport[sport]?.() ?? Promise.reject(new Error(`unexpected read of ${path}`))
    }
    return Promise.resolve(
      path === '/training/thresholds/effective'
        ? { date: '2026-03-10', ...effective }
        : { items, next: null },
    )
  })
}

/** The sports the page asked the effective values of. */
function effectiveSports(): string[] {
  return vi
    .mocked(apiFetch)
    .mock.calls.map((call) => call[0] as string)
    .filter((path) => path.startsWith('/training/thresholds/effective?'))
    .map((path) => new URLSearchParams(path.split('?')[1]).get('sport') ?? '')
}

async function mountView(
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const wrapper = mount(TrainingThresholdsView, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
    },
  })
  await flushPromises()
  return wrapper
}

describe('TrainingThresholdsView', () => {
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

  it('shows the dates of the values as entered in a time zone west of UTC', async () => {
    vi.stubEnv('TZ', 'America/Los_Angeles')
    serve(
      [
        { ...base, id: 'a', metric: 'max_hr', value: 180, effective_from: '2026-03-01' },
        { ...base, id: 'b', metric: 'max_hr', value: 178, effective_from: '2026-02-01' },
      ],
      { resting_hr: { value: 51.5, source: 'measured', as_of: '2026-03-09' } },
    )

    const html = (await mountView()).html()

    expect(html).toContain('Mar 1, 2026')
    expect(html).toContain('Mar 9, 2026')
    expect(html).not.toMatch(/Feb 28, 2026|Jan 31, 2026|Mar 8, 2026/)
    vi.unstubAllEnvs()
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

  it('shows only the thresholds, the load and the zones have their own pages', async () => {
    serve([], {})

    const text = (await mountView()).text()

    expect(text).not.toContain(i18n.global.t('training.zones.title'))
    expect(text).not.toContain(i18n.global.t('training.load.curveTitle'))
    expect(
      vi
        .mocked(apiFetch)
        .mock.calls.some(
          ([path]) => path.includes('zone-sets') || path.startsWith('/training/load'),
        ),
    ).toBe(false)
  })

  describe('the value a detected heart rate is worth today', () => {
    const day = '2024-03-05'
    const activity = { source: 'detected', activity_id: '00000000-0000-4000-8000-000000000009' }
    const measured = (sport: string | null, value: number, metric = 'threshold_hr') => ({
      ...base,
      ...activity,
      id: `${metric}-${sport}`,
      metric,
      sport,
      value,
      effective_from: day,
    })
    const inForce =
      (value: number, source = 'detected', asOf = day) =>
      () =>
        Promise.resolve({
          date: '2026-03-10',
          threshold_hr: { value, source, as_of: asOf },
        })
    const agedToday = (value: string) => i18n.global.t('training.card.agedToday', { value })
    const lead = agedToday('').split('.')[1]!

    it('shows under each sport the value of that sport', async () => {
      serve(
        [measured('run', 167), measured('bike', 160)],
        {},
        {
          run: inForce(165.8),
          bike: inForce(158.8),
        },
      )

      const wrapper = await mountView()
      const scopes = wrapper.findAll('section[aria-label="Threshold heart rate"] li')

      expect(scopes[0]!.text()).toContain('167 bpm')
      expect(scopes[0]!.text()).toContain(agedToday('166 bpm'))
      expect(scopes[1]!.text()).toContain('160 bpm')
      expect(scopes[1]!.text()).toContain(agedToday('159 bpm'))
      expect(effectiveSports().sort()).toEqual(['bike', 'run'])
    })

    it('shows it under a max heart rate for all sports, with no read of a sport', async () => {
      serve([measured(null, 188, 'max_hr')], {
        max_hr: { value: 186.6, source: 'detected', as_of: day },
      })

      const card = (await mountView()).find('section[aria-label="Max heart rate"]').text()

      expect(card).toContain('188 bpm')
      expect(card).toContain(agedToday('187 bpm'))
      expect(effectiveSports()).toEqual([])
    })

    it('says nothing while the value still reads the same', async () => {
      serve([measured('run', 167)], {}, { run: inForce(166.7) })

      const text = (await mountView()).text()

      expect(effectiveSports()).toEqual(['run'])
      expect(text).not.toContain(lead)
    })

    it('does not pass a value entered for all sports on the same day for the measure', async () => {
      serve(
        [
          measured('run', 167),
          { ...base, id: 'e', metric: 'threshold_hr', value: 160, effective_from: day },
        ],
        { threshold_hr: { value: 160, source: 'entered', as_of: day } },
        { run: inForce(160, 'entered') },
      )

      const text = (await mountView()).text()

      expect(effectiveSports()).toEqual(['run'])
      expect(text).not.toContain(lead)
    })

    it('does not pass a measure of another day for the one shown', async () => {
      serve([measured('run', 167)], {}, { run: inForce(170, 'detected', '2024-04-05') })

      expect((await mountView()).text()).not.toContain(lead)
    })

    it('shows it for a measure newer than a value entered for the sport', async () => {
      const entered = { ...base, id: 'e', metric: 'threshold_hr', sport: 'run', value: 160 }
      serve(
        [measured('run', 167), { ...entered, effective_from: '2020-01-01' }],
        {},
        {
          run: inForce(165.8),
        },
      )

      expect((await mountView()).text()).toContain(agedToday('166 bpm'))
    })

    it('does not lower a value entered on the day of the measure it replaced', async () => {
      const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
      serve([measured('run', 167)], {}, { run: inForce(165.8) })
      const wrapper = await mountView(queryClient)
      expect(wrapper.text()).toContain(agedToday('166 bpm'))

      const entered = { ...base, id: 'e', metric: 'threshold_hr', sport: 'run', value: 160 }
      serve(
        [{ ...entered, effective_from: day }],
        {},
        {
          run: () => Promise.reject(new Error('boom')),
        },
      )
      await queryClient.invalidateQueries({ queryKey: ['training'] })
      await flushPromises()

      expect(wrapper.text()).toContain('160 bpm')
      expect(wrapper.text()).not.toContain(lead)
    })

    it('reads no sport whose value in force is entered', async () => {
      serve(
        [
          measured('run', 167),
          {
            ...base,
            id: 'e',
            metric: 'threshold_hr',
            sport: 'run',
            value: 160,
            effective_from: '2024-04-05',
          },
        ],
        {},
      )

      await mountView()

      expect(effectiveSports()).toEqual([])
    })

    it.each([
      ['fails', () => Promise.reject(new Error('boom'))],
      ['is loading', () => new Promise(() => {})],
    ])('shows the page without it when the read of a sport %s', async (_state, run) => {
      serve([measured('run', 167)], {}, { run })

      const wrapper = await mountView()

      expect(effectiveSports()).toEqual(['run'])
      expect(wrapper.text()).toContain('167 bpm')
      expect(wrapper.text()).not.toContain(lead)
      expect(wrapper.text()).not.toContain(i18n.global.t('training.error.title'))
    })
  })

  it('shows the error state when a read fails', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.error.title'))
  })
})
