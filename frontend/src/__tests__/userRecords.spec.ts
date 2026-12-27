import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { Schemas } from '@/types'

import BestEffortHistory from '@/features/activities/components/BestEffortHistory.vue'
import UserRecords from '@/features/activities/components/UserRecords.vue'
import i18n from '@/i18n'
import { apiFetch } from '@/services/http'
import { activityUuid, userUuid } from './fixtures/activity'
import { authedPinia } from './fixtures/authedPinia'
import { makeBestEffortDto } from './fixtures/bestEfforts'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const USER_ID = userUuid(7)

const run: Schemas['UserRecordsRead'] = {
  records: [
    {
      record_type: 'run_5k',
      efforts: [
        makeBestEffortDto(),
        makeBestEffortDto({
          activity_id: activityUuid(2),
          activity_start_at: null,
          elapsed_seconds: 1260,
        }),
      ],
    },
    { record_type: 'run_10k', efforts: [] },
  ],
}

/** Answers each records request with the sport's records, and a history with nothing. */
function answer(bySport: Partial<Record<string, Schemas['UserRecordsRead']>>): void {
  vi.mocked(apiFetch).mockImplementation((async (path: string) => {
    const sport = /records\?sport=(\w+)/.exec(path)?.[1]
    return sport
      ? (bySport[sport] ?? { records: [] })
      : { items: [], num_records: 50, next_cursor: null, detail_days: null }
  }) as never)
}

async function mountRecords(
  own = true,
  units: 'metric' | 'imperial' = 'metric',
  queryClient = new QueryClient(),
) {
  const wrapper = mount(UserRecords, {
    props: { userId: USER_ID, own, units },
    global: {
      plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient }]],
      stubs: { RouterLink: RouterLinkStub },
    },
  })
  await flushPromises()
  return wrapper
}

describe('UserRecords', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows the places of each record, each linking to its activity', async () => {
    answer({ run })

    const wrapper = await mountRecords()

    const record = wrapper.get('[data-testid="record-run_5k"]')
    expect(record.get('h3').text()).toBe('5 km')
    const places = record.findAll('ol > li')
    expect(places).toHaveLength(2)
    expect(places[0]!.text()).toContain('20:00')
    expect(places[0]!.text()).toContain('4:00 min/km')
    expect(places[0]!.text()).toContain('Mar 5, 2026')
    expect(places[1]!.text()).toContain('21:00')
    // Only this record has efforts, so these are its links.
    expect(wrapper.findAllComponents(RouterLinkStub).map((link) => link.props('to'))).toEqual([
      { name: 'activity', params: { id: activityUuid(1) } },
      { name: 'activity', params: { id: activityUuid(2) } },
    ])
    wrapper.unmount()
  })

  it('shows the date where the activity took place', async () => {
    const abroad = makeBestEffortDto({
      activity_start_at: '2026-03-05T20:00:00Z',
      timezone: 'Asia/Tokyo',
    })
    answer({ run: { records: [{ record_type: 'run_5k', efforts: [abroad] }] } })

    const wrapper = await mountRecords()

    expect(wrapper.get('[data-testid="record-date"]').text()).toBe('Mar 6, 2026')
    wrapper.unmount()
  })

  it('shows no date for an effort without one', async () => {
    answer({ run })

    const wrapper = await mountRecords()

    const place = wrapper.get('[data-testid="record-run_5k"]').findAll('ol > li')[1]!
    expect(place.find('[data-testid="record-date"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Invalid')
    wrapper.unmount()
  })

  it('shows -- and offers no history for a record without efforts', async () => {
    answer({ run })

    const wrapper = await mountRecords()

    const record = wrapper.get('[data-testid="record-run_10k"]')
    expect(record.text()).toContain('--')
    expect(record.find('button').exists()).toBe(false)
    wrapper.unmount()
  })

  it('reads the records of the sport switched to', async () => {
    answer({
      run,
      bike: {
        records: [
          {
            record_type: 'bike_power_5s',
            efforts: [
              makeBestEffortDto({
                record_type: 'bike_power_5s',
                elapsed_seconds: null,
                distance_meters: null,
                average_power_watts: 900,
                duration_seconds: 5,
              }),
            ],
          },
        ],
      },
    })
    const wrapper = await mountRecords()

    const bike = wrapper.findAll('[role="tab"]')[1]!
    expect(bike.text()).toBe('Cycling')
    await bike.trigger('mousedown', { button: 0 })
    await flushPromises()

    expect(wrapper.text()).toContain('900 W')
    expect(wrapper.find('[data-testid="record-run_5k"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([
    [true, 'No records yet'],
    [false, 'No records to show'],
  ])('shows one empty state for a sport without any effort (own: %s)', async (own, title) => {
    answer({ run: { records: [{ record_type: 'run_10k', efforts: [] }] } })

    const wrapper = await mountRecords(own)

    expect(wrapper.text()).toContain(title)
    expect(wrapper.find('[data-testid="record-run_10k"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('offers to try again when the records cannot be read', async () => {
    vi.mocked(apiFetch).mockRejectedValueOnce(new Error('network'))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = await mountRecords(true, 'metric', client)
    expect(wrapper.get('[role="alert"]').text()).toContain("Couldn't load the records")

    answer({ run })
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()

    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('opens and closes the history of a record', async () => {
    answer({ run })
    const wrapper = await mountRecords()
    const button = wrapper.get('[data-testid="record-run_5k"] button')
    expect(button.text()).toContain('History')
    expect(button.text()).toContain('5 km')
    expect(button.attributes('aria-expanded')).toBe('false')
    expect(wrapper.findComponent(BestEffortHistory).exists()).toBe(false)

    await button.trigger('click')
    await flushPromises()

    expect(button.attributes('aria-expanded')).toBe('true')
    const history = wrapper.getComponent(BestEffortHistory)
    expect(history.props()).toMatchObject({ userId: USER_ID, recordType: 'run_5k' })
    expect(history.element.id).toBe(button.attributes('aria-controls'))

    await button.trigger('click')

    expect(wrapper.findComponent(BestEffortHistory).exists()).toBe(false)
    wrapper.unmount()
  })
})
