import { beforeEach, describe, expect, it, vi } from 'vitest'

import { toValue, ref } from 'vue'
import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ChartRenderOptions } from '@/composables/useChartProvider'
import type { RecordType } from '@/features/activities/types'
import type { Units } from '@/features/activities/utils/format'
import type { Schemas } from '@/types'

import BestEffortHistory from '@/features/activities/components/BestEffortHistory.vue'
import { useMetricChart } from '@/composables/useMetricChart'
import i18n from '@/i18n'
import { apiFetch } from '@/services/http'
import { activityUuid, userUuid } from './fixtures/activity'
import { authedPinia } from './fixtures/authedPinia'
import { makeBestEffortDto } from './fixtures/bestEfforts'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/composables/useMetricChart', () => ({
  useMetricChart: vi.fn<typeof useMetricChart>(),
}))

const newer = makeBestEffortDto({
  activity_id: activityUuid(2),
  activity_start_at: '2026-04-05T12:00:00Z',
  elapsed_seconds: 1150,
})
const older = makeBestEffortDto()

function slice(
  items: Schemas['BestEffortRead'][],
  overrides: Partial<Schemas['BestEffortHistoryPage']> = {},
): Schemas['BestEffortHistoryPage'] {
  return { items, num_records: 50, next_cursor: null, detail_days: null, ...overrides }
}

async function mountHistory(recordType: RecordType = 'run_5k', units: Units = 'metric') {
  const wrapper = mount(BestEffortHistory, {
    props: { userId: userUuid(7), recordType, units },
    global: {
      plugins: [
        i18n,
        authedPinia(),
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs: { RouterLink: RouterLinkStub },
    },
  })
  await flushPromises()
  return wrapper
}

/** What the chart on the page was last asked to draw. */
function chart(): ChartRenderOptions {
  return toValue(vi.mocked(useMetricChart).mock.lastCall![0])
}

const rows = (wrapper: Awaited<ReturnType<typeof mountHistory>>) =>
  wrapper
    .findAll('tbody tr')
    .map((row) => row.findAll('th, td').map((cell) => cell.text().replace(/\s+/g, ' ')))

const message = 'Detail is available for the last 30 days'

describe('BestEffortHistory', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(useMetricChart).mockClear()
  })

  it('lists the newest first and charts the times oldest first, faster at the top', async () => {
    vi.mocked(apiFetch).mockResolvedValue(slice([newer, older]))

    const wrapper = await mountHistory()

    expect(rows(wrapper)).toEqual([
      ['Apr 5, 2026', '19:10 3:50 min/km'],
      ['Mar 5, 2026', '20:00 4:00 min/km'],
    ])
    expect(wrapper.findAllComponents(RouterLinkStub)[0]!.props('to')).toEqual({
      name: 'activity',
      params: { id: activityUuid(2) },
    })
    expect(chart()).toMatchObject({ kind: 'line' })
    expect(chart().labels).toEqual(['Mar 5, 2026', 'Apr 5, 2026'])
    expect(chart().series[0]!.data).toEqual([1200, 1150])
    expect(chart().valueFormat?.(1150)).toBe('19:10')
    expect(chart().locked).toBeUndefined()
    expect(wrapper.find('button').exists()).toBe(false)
    wrapper.unmount()
  })

  it('dates each effort where its activity took place', async () => {
    vi.mocked(apiFetch).mockResolvedValue(
      slice([
        makeBestEffortDto({ activity_start_at: '2026-03-05T20:00:00Z', timezone: 'Asia/Tokyo' }),
      ]),
    )

    const wrapper = await mountHistory()

    expect(rows(wrapper)[0]![0]).toBe('Mar 6, 2026')
    expect(chart().labels).toEqual(['Mar 6, 2026'])
    wrapper.unmount()
  })

  it('loads the older efforts by the cursor', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(slice([newer], { next_cursor: 'abc' }))
      .mockResolvedValueOnce(slice([older]))
    const wrapper = await mountHistory()
    expect(rows(wrapper)).toHaveLength(1)

    await wrapper.get('button').trigger('click')
    await flushPromises()

    expect(vi.mocked(apiFetch).mock.calls[1]?.[0]).toContain('cursor=abc')
    expect(rows(wrapper)).toHaveLength(2)
    expect(chart().series[0]!.data).toEqual([1200, 1150])
    expect(wrapper.find('button').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([
    ['bike_power_20min', { average_power_watts: 250 }, 'metric', 250, '250 W'],
    ['bike_longest', { distance_meters: 100000 }, 'imperial', 62.137, '62.14 mi'],
    ['swim_pool_longest', { distance_meters: 2000 }, 'metric', 2000, '2,000 m'],
    ['bike_most_elevation', { elevation_gain_meters: 1000 }, 'imperial', 3280.84, '3,281 ft'],
  ] as const)(
    'charts %s in the units of the user',
    async (record_type, values, units, plotted, label) => {
      vi.mocked(apiFetch).mockResolvedValue(
        slice([
          makeBestEffortDto({
            record_type,
            elapsed_seconds: null,
            distance_meters: null,
            ...values,
          }),
        ]),
      )

      const wrapper = await mountHistory(record_type, units)

      expect(chart().series[0]!.data[0]).toBeCloseTo(plotted, 2)
      expect(chart().valueFormat?.(plotted)).toBe(label)
      expect(rows(wrapper)[0]![1]).toBe(label)
      wrapper.unmount()
    },
  )

  it('tells the owner with a limit, on the chart and after the last effort', async () => {
    vi.mocked(apiFetch).mockResolvedValue(slice([newer], { detail_days: 30 }))

    const wrapper = await mountHistory()

    expect(chart().locked).toEqual({ share: 1, message })
    const notes = wrapper.findAll('[data-testid="history-detail-days"]')
    expect(notes.map((note) => note.text())).toEqual([message, message])
    expect(notes[0]!.classes()).toContain('sr-only')
    wrapper.unmount()
  })

  // Efforts of a later slice are sent, so the chart does not stand for them with a made-up shape.
  it('draws nothing in their place while there are more efforts to load', async () => {
    vi.mocked(apiFetch).mockResolvedValue(slice([newer], { detail_days: 30, next_cursor: 'abc' }))

    const wrapper = await mountHistory()

    expect(chart().locked).toBeUndefined()
    expect(wrapper.find('[data-testid="history-detail-days"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows a placeholder, never "no efforts", when the limit leaves out all of them', async () => {
    vi.mocked(apiFetch).mockResolvedValue(slice([], { detail_days: 30 }))

    const wrapper = await mountHistory()

    const placeholder = wrapper.get('[data-slot="locked-placeholder"]')
    expect(placeholder.text()).toBe(message)
    expect(wrapper.text()).not.toContain('There are no efforts')
    expect(useMetricChart).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('says only that there is nothing to see in an empty history', async () => {
    vi.mocked(apiFetch).mockResolvedValue(slice([]))

    const wrapper = await mountHistory()

    expect(wrapper.text()).toBe('There are no efforts you can see here')
    wrapper.unmount()
  })

  it('offers to try again when the history cannot be read', async () => {
    vi.mocked(apiFetch).mockRejectedValueOnce(new Error('network'))
    const wrapper = await mountHistory()
    expect(wrapper.get('[role="alert"]').text()).toContain("Couldn't load the history")

    vi.mocked(apiFetch).mockResolvedValue(slice([older]))
    await wrapper.get('[role="alert"] button').trigger('click')
    await flushPromises()

    expect(rows(wrapper)).toHaveLength(1)
    wrapper.unmount()
  })
})
