import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { ChartInstance } from '@/composables/useChartProvider'
import type { MapInstance, MapRenderOptions } from '@/composables/useMapProvider'

import ActivityDetailView from '@/features/activities/views/ActivityDetailView.vue'
import {
  fetchActivityDetail,
  fetchActivityStreams,
} from '@/features/activities/services/activities'
import {
  mapActivityBestEffort,
  mapActivityRecord,
} from '@/features/activities/services/bestEfforts'
import { setChartProvider } from '@/composables/useChartProvider'
import { setMapProvider, useMapProvider } from '@/composables/useMapProvider'
import i18n from '@/i18n'
import { apiFetch } from '@/services/http'
import { activityUuid, makeActivity } from './fixtures/activity'
import { makeActivityBestEffortDto, makeActivityRecordDto } from './fixtures/bestEfforts'

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { id: activityUuid(1) }, hash: '' }),
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
  RouterLink: { template: '<a><slot /></a>' },
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  fetchActivityDetail: vi.fn<typeof fetchActivityDetail>(),
  fetchActivityStreams: vi.fn<typeof fetchActivityStreams>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))
vi.mock('@/providers', () => ({ useRenderProvidersReady: () => ref(true) }))

/** The options the map was last drawn with. */
let map: MapRenderOptions
const highlight = vi.fn<ChartInstance['highlight']>()

const ID = activityUuid(1)
/** Ten samples a second apart, going north a degree each, with the heart rate on a chart. */
const SECONDS = Array.from({ length: 10 }, (_, index) => index)
const at = (index: number) => ({ lat: index, lng: 0 })

async function mountView() {
  const section = { start_offset_seconds: 2, end_offset_seconds: 6 }
  const whole = { start_offset_seconds: null, end_offset_seconds: null }
  vi.mocked(fetchActivityDetail).mockResolvedValue({
    activity: makeActivity({
      id: ID,
      personalRecords: [
        makeActivityRecordDto({ activity_id: ID, ...section }),
        makeActivityRecordDto({ activity_id: ID, record_type: 'run_longest', ...whole }),
      ].map(mapActivityRecord),
    }),
    laps: [],
    sets: [],
    lengths: [],
    climbs: [],
    bestEfforts: [
      makeActivityBestEffortDto({ rank_when_set: 1, ...section }),
      makeActivityBestEffortDto({
        record_type: 'run_1k',
        start_offset_seconds: 0,
        end_offset_seconds: 3,
      }),
      makeActivityBestEffortDto({ record_type: 'run_longest', ...whole }),
    ].map(mapActivityBestEffort),
    workoutSteps: [],
    legs: null,
    owner: null,
    originalFileFormat: null,
    detailLock: {
      locked: false,
      days: null,
      laps: false,
      workout: false,
      lengths: false,
      climbs: false,
      bestEfforts: false,
    },
  })
  const wrapper = mount(ActivityDetailView, {
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
  })
  await flushPromises()
  const rows = wrapper.findAll('[data-testid="activity-best-efforts"] tbody tr')
  return { wrapper, rows, buttons: wrapper.findAll('[data-testid="activity-best-efforts"] button') }
}

describe('the section of a best effort on the page of its activity', () => {
  const noMap = useMapProvider().provider

  beforeEach(() => {
    highlight.mockReset()
    vi.mocked(apiFetch).mockResolvedValue([])
    vi.mocked(fetchActivityStreams).mockResolvedValue({
      offsetsMs: SECONDS.map((second) => second * 1000),
      latitude: SECONDS,
      longitude: SECONDS.map(() => 0),
      heartRate: SECONDS.map((second) => 120 + second),
      elevation: null,
      power: null,
      cadence: null,
      speed: null,
      pace: null,
      temperature: null,
      distance: null,
      hrZones: null,
      powerZones: null,
      paceZones: null,
      decouplingPercent: null,
    })
    setMapProvider({
      ...noMap,
      mount(_target, options): MapInstance {
        map = options
        return {
          update(next) {
            map = next
          },
          recenter() {},
          destroy() {},
        }
      },
    })
    setChartProvider({
      name: 'fake',
      mount: () => ({ update() {}, highlight, destroy() {} }),
    })
  })

  afterEach(() => setMapProvider(noMap))

  it('marks the places the activity took at the end of their section', async () => {
    const { wrapper } = await mountView()

    expect(map.pins?.map(({ id, point, label }) => ({ id, point, label }))).toEqual([
      { id: 'run_5k', point: at(6), label: 'Personal record · 5 km' },
    ])
    expect(map.highlight).toBeNull()
    wrapper.unmount()
  })

  it('shows the section of the row under the pointer on the map and the charts', async () => {
    const { wrapper, rows } = await mountView()

    await rows[0]!.trigger('mouseenter')

    expect(map.highlight?.points).toEqual([2, 3, 4, 5, 6].map(at))
    expect(map.highlight?.color).toBe(map.track.lines[0]?.color)
    expect(highlight).toHaveBeenLastCalledWith({ from: 2 / 60, to: 6 / 60 })

    await rows[0]!.trigger('mouseleave')

    expect(map.highlight).toBeNull()
    expect(highlight).toHaveBeenLastCalledWith(null)
    wrapper.unmount()
  })

  it('shows nothing for a record of the whole activity, whose row has no button', async () => {
    const { wrapper, rows, buttons } = await mountView()

    await rows[2]!.trigger('mouseenter')

    expect(map.highlight).toBeNull()
    expect(highlight).not.toHaveBeenCalled()
    expect(buttons.map((button) => button.text())).toEqual(['00:02 – 00:06', '00:00 – 00:03'])
    wrapper.unmount()
  })

  it('keeps a chosen section shown until it is chosen again, and shows another one meanwhile', async () => {
    const { wrapper, rows, buttons } = await mountView()
    const pressed = () => buttons.map((button) => button.attributes('aria-pressed'))

    await buttons[0]!.trigger('click')
    expect(pressed()).toEqual(['true', 'false'])
    expect(map.highlight?.points).toHaveLength(5)

    await rows[1]!.trigger('mouseenter')
    expect(map.highlight?.points).toEqual([0, 1, 2, 3].map(at))
    await rows[1]!.trigger('mouseleave')
    expect(map.highlight?.points).toHaveLength(5)

    await buttons[0]!.trigger('click')
    expect(pressed()).toEqual(['false', 'false'])
    expect(map.highlight).toBeNull()
    wrapper.unmount()
  })

  it('shows the section of a focused button, for the keyboard', async () => {
    const { wrapper, buttons } = await mountView()

    await buttons[1]!.trigger('focus')
    expect(map.highlight?.points).toEqual([0, 1, 2, 3].map(at))

    await buttons[1]!.trigger('blur')
    expect(map.highlight).toBeNull()
    wrapper.unmount()
  })

  it('shows the section of a hovered pin and emphasises its row', async () => {
    const { wrapper, rows } = await mountView()

    map.onPinHover?.('run_5k')
    await flushPromises()

    expect(map.highlight?.points).toHaveLength(5)
    expect(rows.map((row) => row.classes('bg-muted'))).toEqual([true, false, false])
    wrapper.unmount()
  })

  it('lets go of a section on the second tap of its pin, though no pointer leaves it', async () => {
    const { wrapper } = await mountView()

    for (const shown of [5, undefined]) {
      map.onPinHover?.('run_5k')
      map.onPinSelect?.('run_5k')
      await flushPromises()
      expect(map.highlight?.points.length).toBe(shown)
    }
    wrapper.unmount()
  })
})
