import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { SleepListEntry } from '@/features/health/types'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import HealthSleepHypnogram from '@/features/health/components/HealthSleepHypnogram.vue'
import HealthSleepListItem from '@/features/health/components/HealthSleepListItem.vue'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', () => ({ apiFetch: vi.fn<typeof apiFetch>() }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ units: 'metric' }) }),
}))

/** A list row: the record's metrics and the flag, with no stage rows. */
function makeRow(overrides: Partial<SleepListEntry> = {}): SleepListEntry {
  return {
    id: '00000000-0000-4000-8000-000000000005',
    userId: '00000000-0000-4000-8000-000000000009',
    version: 1,
    date: '2026-06-25',
    sleepStartTimeLocal: null,
    sleepEndTimeLocal: null,
    totalSleepSeconds: 8 * 3600,
    deepSleepSeconds: null,
    lightSleepSeconds: null,
    remSleepSeconds: null,
    awakeSleepSeconds: null,
    sleepScoreOverall: 82,
    sleepScoreDuration: null,
    sleepScoreQuality: null,
    sleepScoreOrigin: null,
    deepPercentageScore: null,
    lightPercentageScore: null,
    remPercentageScore: null,
    awakeCountScore: null,
    restingHeartRate: null,
    avgHeartRate: null,
    minHeartRate: null,
    maxHeartRate: null,
    avgSkinTempDeviation: null,
    avgSkinTemp: null,
    hrvStatus: null,
    overnightHrv: null,
    overnightHrvSdnn: null,
    avgSpo2: null,
    lowestSpo2: null,
    highestSpo2: null,
    avgRespiration: null,
    lowestRespiration: null,
    highestRespiration: null,
    avgSleepStress: null,
    awakeCount: null,
    dataSourceId: '00000000-0000-4000-8000-0000000000d1',
    source: 'manual',
    hasSleepStages: true,
    ...overrides,
  }
}

const fullDto = {
  id: '00000000-0000-4000-8000-000000000005',
  user_id: '00000000-0000-4000-8000-000000000009',
  version: 1,
  date: '2026-06-25',
  sleep_stages: [
    {
      stage_type: 'deep',
      start_time_gmt: '2026-06-24T23:00:00',
      end_time_gmt: '2026-06-25T00:30:00',
      duration_seconds: 5400,
    },
  ],
}

const LABELS: Record<string, string> = { garmin: 'Garmin Connect', manual: 'Entered in Endurain' }

function mountRow(entry: SleepListEntry, retry = true) {
  return mountNights([entry], retry)
}

function mountNights(entries: SleepListEntry[], retry = true) {
  return mount(HealthSleepListItem, {
    props: {
      day: { date: '2026-06-25', records: entries },
      labelOf: (id: string) => LABELS[id] ?? '',
    },
    global: {
      plugins: [
        i18n,
        authedPinia(),
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry } } }) },
        ],
      ],
    },
  })
}

const toggle = (wrapper: ReturnType<typeof mountRow>) =>
  wrapper.get(`button[aria-label="${i18n.global.t('health.sleep.toggleDetails')}"]`)

describe('HealthSleepListItem overnight readings', () => {
  const bare = { sleepScoreOverall: null, hasSleepStages: false }

  async function openDetails(entry: SleepListEntry) {
    const wrapper = mountRow(entry)
    await toggle(wrapper).trigger('click')
    const tabs = wrapper.findAll('[role="tab"]')
    await tabs[1]!.trigger('mousedown', { button: 0 })
    await flushPromises()
    return wrapper
  }

  it.each([
    [47, '47 ms'],
    [47.5, '47.5 ms'],
  ])('shows %s in the details of a night that has nothing else', async (overnightHrv, shown) => {
    const wrapper = await openDetails(makeRow({ ...bare, overnightHrv }))

    expect(wrapper.text()).toContain('Overnight HRV')
    expect(wrapper.text()).toContain(shown)
  })

  it.each([
    ['overnightHrvSdnn', 55.5, 'Overnight HRV (SDNN)', '55.5 ms'],
    ['avgSkinTemp', 34.24, 'Skin temperature', '34.2 °C'],
  ])('shows a night that has only %s', async (field, value, name, shown) => {
    const wrapper = await openDetails(makeRow({ ...bare, [field]: value }))

    expect(wrapper.text()).toContain(name)
    expect(wrapper.text()).toContain(shown)
  })

  it('leaves it out of a night without one', async () => {
    const wrapper = await openDetails(makeRow({ ...bare, restingHeartRate: 50 }))

    expect(wrapper.text()).toContain('50 bpm')
    expect(wrapper.text()).not.toContain('Overnight HRV')
  })
})

describe('HealthSleepListItem score', () => {
  it.each([
    ['provider', 'Garmin Connect'],
    ['endurain', 'Endurain'],
  ] as const)('says whose the scores of a %s score are', async (sleepScoreOrigin, author) => {
    const wrapper = mountRow(
      makeRow({
        hasSleepStages: false,
        dataSourceId: 'garmin',
        source: 'garmin',
        sleepScoreOrigin,
      }),
    )
    await toggle(wrapper).trigger('click')

    const row = wrapper.findAll('dl > div').find((item) => item.text().startsWith('Scored by'))
    expect(row?.get('dd').text()).toBe(author)
  })

  it('says nothing for a night without a score', async () => {
    const wrapper = mountRow(makeRow({ hasSleepStages: false, sleepScoreQuality: 'GOOD' }))
    await toggle(wrapper).trigger('click')

    expect(wrapper.text()).not.toContain('Scored by')
  })
})

describe('HealthSleepListItem stage timeline', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('reads no record until the row is expanded', async () => {
    const wrapper = mountRow(makeRow())
    await flushPromises()

    expect(apiFetch).not.toHaveBeenCalled()
    expect(wrapper.findComponent(HealthSleepHypnogram).exists()).toBe(false)
  })

  it('reads the record when expanded and draws the hypnogram from its stages', async () => {
    let resolve: (value: unknown) => void = () => undefined
    vi.mocked(apiFetch).mockReturnValue(new Promise((done) => (resolve = done)))
    const wrapper = mountRow(makeRow())

    await toggle(wrapper).trigger('click')

    expect(apiFetch).toHaveBeenCalledWith(
      '/health/sleep/00000000-0000-4000-8000-000000000005',
      expect.anything(),
    )
    expect(wrapper.text()).toContain(i18n.global.t('health.sleep.detail.stagesLoading'))
    expect(wrapper.findComponent(HealthSleepHypnogram).exists()).toBe(false)

    resolve(fullDto)
    await flushPromises()

    const hypnogram = wrapper.findComponent(HealthSleepHypnogram)
    expect(hypnogram.exists()).toBe(true)
    expect(hypnogram.props('stages')).toEqual([
      {
        stageType: 'deep',
        startTimeGmt: '2026-06-24T23:00:00',
        endTimeGmt: '2026-06-25T00:30:00',
        durationSeconds: 5400,
      },
    ])
  })

  it("draws the timeline in the sleeper's own time, whatever the viewer's zone", async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      ...fullDto,
      sleep_stages: [
        {
          stage_type: 'deep',
          start_time_gmt: '2026-06-24T23:00:00Z',
          end_time_gmt: '2026-06-25T00:30:00Z',
          duration_seconds: 5400,
        },
      ],
    })
    const wrapper = mountRow(makeRow({ sleepStartTimeLocal: '2026-06-25T08:00:00' }))
    await toggle(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.getComponent(HealthSleepHypnogram).props('offsetMinutes')).toBe(9 * 60)
  })

  it('shows an error when the record cannot be read', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))
    const wrapper = mountRow(makeRow(), false)

    await toggle(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('health.sleep.detail.stagesError'))
    expect(wrapper.findComponent(HealthSleepHypnogram).exists()).toBe(false)
  })

  it('never reads the record for a night without stages', async () => {
    const wrapper = mountRow(makeRow({ hasSleepStages: false }))

    await toggle(wrapper).trigger('click')
    await flushPromises()

    expect(apiFetch).not.toHaveBeenCalled()
    expect(wrapper.findComponent(HealthSleepHypnogram).exists()).toBe(false)
  })

  it('reads the stages of the night whose details are opened, on a day with two sources', async () => {
    const wrapper = mountNights([
      makeRow({ id: 'night-garmin', dataSourceId: 'garmin', source: 'garmin' }),
      makeRow({ id: 'night-manual', dataSourceId: 'manual', totalSleepSeconds: 6 * 3600 }),
    ])
    vi.mocked(apiFetch).mockResolvedValue(fullDto)

    await wrapper.get('[aria-expanded]').trigger('click')
    const nights = wrapper.findAll('li')
    expect(nights.map((night) => night.text())).toEqual([
      expect.stringContaining('Garmin Connect'),
      expect.stringContaining('Entered in Endurain'),
    ])
    expect(apiFetch).not.toHaveBeenCalled()

    await nights[1]!.get('[aria-label="Toggle sleep details"]').trigger('click')
    await flushPromises()

    expect(vi.mocked(apiFetch).mock.calls.map(([path]) => path)).toEqual([
      '/health/sleep/night-manual',
    ])
    expect(nights[0]!.findComponent(HealthSleepHypnogram).exists()).toBe(false)
    expect(nights[1]!.findComponent(HealthSleepHypnogram).exists()).toBe(true)
  })

  it('shows respiration with its decimal, and a whole number without one', async () => {
    const wrapper = mountRow(
      makeRow({ hasSleepStages: false, avgRespiration: 14.5, lowestRespiration: 11 }),
    )
    await toggle(wrapper).trigger('click')
    const details = wrapper
      .findAll('[role="tab"]')
      .find((tab) => tab.text() === i18n.global.t('health.sleep.detail.tabDetails'))
    await details?.trigger('mousedown', { button: 0 })
    await flushPromises()

    const shown = wrapper.findAll('dd').map((value) => value.text())
    expect(shown).toContain('14.5')
    expect(shown).toContain('11')
  })

  it('shows blood oxygen with its decimal, and a whole number without one', async () => {
    const wrapper = mountRow(makeRow({ hasSleepStages: false, avgSpo2: 95.4, lowestSpo2: 90 }))
    await toggle(wrapper).trigger('click')
    await wrapper.findAll('[role="tab"]')[1]!.trigger('mousedown', { button: 0 })
    await flushPromises()

    const shown = wrapper.findAll('dd').map((value) => value.text())
    expect(shown).toContain('95.4%')
    expect(shown).toContain('90%')
  })

  it('offers no details for a night with nothing but its duration', () => {
    const wrapper = mountRow(makeRow({ hasSleepStages: false, sleepScoreOverall: null }))

    expect(wrapper.find('[aria-label="Toggle sleep details"]').exists()).toBe(false)
  })
})
