import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { defineComponent, h, onMounted, ref } from 'vue'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import HeatmapView from '@/features/heatmap/views/HeatmapView.vue'

const { route, replace, fitBounds } = vi.hoisted(() => ({
  route: { query: {} as Record<string, unknown> },
  replace: vi.fn<(to: unknown) => Promise<void>>(() => Promise.resolve()),
  fitBounds: vi.fn<(bounds: unknown) => void>(),
}))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ replace }),
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

/** Stands in for the MapLibre map, which jsdom cannot draw: it reports a viewport around Lisbon once. */
const MapStub = defineComponent({
  props: { points: { type: Array, default: () => [] }, cellSizePx: { type: Number, default: 0 } },
  emits: ['viewport-change'],
  setup(_, { emit, expose }) {
    expose({ fitBounds })
    onMounted(() =>
      emit('viewport-change', { zoom: 12, west: -9.2, south: 38.6, east: -9.0, north: 38.8 }),
    )
    return () => h('div')
  },
})

const EMPTY = { zoom: 12, cell_size_px: 8, max_count: 0, bounds: null, cells: [] }

/** Answers the activity types read and the heatmap read. */
function answer(heatmap: () => Promise<unknown>): void {
  vi.mocked(apiFetch).mockImplementation((path: string) =>
    path.startsWith('/activities/heatmap')
      ? heatmap()
      : Promise.resolve({ run: 'Run', ride: 'Ride' }),
  )
}

function heatmapPaths(): string[] {
  return vi
    .mocked(apiFetch)
    .mock.calls.map(([path]) => path)
    .filter((path) => path.startsWith('/activities/heatmap'))
}

/** The query of the last heatmap read. */
function lastSearch(): URLSearchParams {
  const paths = heatmapPaths()
  return new URLSearchParams(paths[paths.length - 1]!.split('?')[1])
}

/** Picks whose activities count, as a pointer does. */
async function pickScope(wrapper: VueWrapper, scope: 'mine' | 'visible'): Promise<void> {
  const label = i18n.global.t(`activities.heatmap.scope.${scope}`)
  const tab = wrapper.findAll('[role="tab"]').find((candidate) => candidate.text() === label)
  await tab!.trigger('mousedown', { button: 0 })
  await flushPromises()
}

/** The values the type filter offers, without the one for every type. */
function offeredTypes(wrapper: VueWrapper): string[] {
  return wrapper
    .findAll('#heatmap-type-filter option')
    .map((option) => option.attributes('value') ?? '')
    .filter((value) => value !== '')
}

/** The answer to one request too many. */
function rateLimited(seconds: number): HttpError {
  return new HttpError(
    429,
    'Too Many Requests',
    null,
    'urn:endurain:error:too-many-requests',
    null,
    [],
    seconds,
  )
}

async function mountView() {
  const wrapper = mount(HeatmapView, {
    global: {
      plugins: [
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
      stubs: { HeatmapMap: MapStub },
    },
  })
  // The map's viewport is debounced before it is read.
  await vi.advanceTimersByTimeAsync(300)
  await flushPromises()
  return wrapper
}

describe('HeatmapView', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.mocked(apiFetch).mockReset()
    fitBounds.mockReset()
    replace.mockClear()
    route.query = {}
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('reads the heatmap of the area around the viewport the map reports', async () => {
    answer(() => Promise.resolve(EMPTY))

    await mountView()

    const [path] = heatmapPaths()
    const search = new URLSearchParams(path!.split('?')[1])
    expect(search.get('zoom')).toBe('12')
    expect(Number(search.get('west'))).toBeLessThan(-9.2)
    expect(Number(search.get('north'))).toBeGreaterThan(38.8)
  })

  it('heads the page with its title and subtitle', async () => {
    answer(() => Promise.resolve(EMPTY))

    const wrapper = await mountView()

    expect(wrapper.get('h1').text()).toBe(i18n.global.t('activities.heatmap.title'))
    expect(wrapper.get('header p').text()).toBe(i18n.global.t('activities.heatmap.subtitle'))
  })

  it('says so when no activity with a route matches', async () => {
    answer(() => Promise.resolve(EMPTY))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.empty'))
  })

  it('shows the error state when the heatmap cannot be read', async () => {
    answer(() => Promise.reject(new Error('offline')))

    const wrapper = await mountView()
    // A network failure is retried once, a second later.
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.error.title'))
  })

  it('reads the heatmap again with the type the user picks', async () => {
    answer(() => Promise.resolve(EMPTY))
    const wrapper = await mountView()

    await wrapper.find('#heatmap-type-filter').setValue('ride')
    await flushPromises()

    const paths = heatmapPaths()
    const last = paths[paths.length - 1]!
    expect(new URLSearchParams(last.split('?')[1]).get('type')).toBe('ride')
  })

  it('starts from the filters in the URL', async () => {
    route.query = { type: 'run', startDate: '2026-01-01' }
    answer(() => Promise.resolve(EMPTY))

    await mountView()

    const search = new URLSearchParams(heatmapPaths()[0]!.split('?')[1])
    expect(search.get('type')).toBe('run')
    expect(search.get('start_date')).toBe('2026-01-01')
  })

  it('fits the map to the routes with the first answer and again when the filters change', async () => {
    const bounds = { south: 38.6, west: -9.2, north: 38.8, east: -9.0 }
    answer(() =>
      Promise.resolve({
        ...EMPTY,
        max_count: 1,
        bounds,
        cells: [{ latitude: 38.7, longitude: -9.1, count: 1 }],
      }),
    )
    const wrapper = await mountView()

    expect(fitBounds).toHaveBeenCalledTimes(1)
    expect(fitBounds).toHaveBeenCalledWith([
      [38.6, -9.2],
      [38.8, -9.0],
    ])

    await wrapper.find('#heatmap-type-filter').setValue('ride')
    await flushPromises()
    expect(fitBounds).toHaveBeenCalledTimes(2)

    // Back to every type: the answer is cached, and the map is fitted again all the same.
    await wrapper.find('#heatmap-type-filter').setValue('')
    await flushPromises()
    expect(fitBounds).toHaveBeenCalledTimes(3)
  })

  it('does not fit the map when no route matches', async () => {
    answer(() => Promise.resolve(EMPTY))

    await mountView()

    expect(fitBounds).not.toHaveBeenCalled()
  })

  it('keeps the cells it drew when a later request fails', async () => {
    let calls = 0
    answer(() => {
      calls += 1
      return calls === 1
        ? Promise.resolve({
            ...EMPTY,
            max_count: 1,
            cells: [{ latitude: 38.7, longitude: -9.1, count: 1 }],
          })
        : Promise.reject(new Error('offline'))
    })
    const wrapper = await mountView()

    await wrapper.find('#heatmap-type-filter').setValue('ride')
    await vi.advanceTimersByTimeAsync(1000)
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.error.title'))
    expect(wrapper.findComponent(MapStub).props('points')).toHaveLength(1)
  })

  it('waits as long as the server asks and reads again when it is rate limited', async () => {
    let calls = 0
    answer(() => {
      calls += 1
      return calls === 1 ? Promise.reject(rateLimited(20)) : Promise.resolve(EMPTY)
    })
    const wrapper = await mountView()

    await vi.advanceTimersByTimeAsync(19_000)
    expect(heatmapPaths()).toHaveLength(1)
    expect(wrapper.text()).not.toContain(i18n.global.t('activities.heatmap.error.title'))

    await vi.advanceTimersByTimeAsync(1_000)
    await flushPromises()
    expect(heatmapPaths()).toHaveLength(2)
    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.empty'))
  })

  it('says how long to wait, not to check the connection, when it stays rate limited', async () => {
    answer(() => Promise.reject(rateLimited(20)))
    const wrapper = await mountView()

    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()

    expect(wrapper.text()).toContain(
      i18n.global.t('app.retryAfter.tooManyAttempts', { seconds: 20 }),
    )
    expect(wrapper.text()).not.toContain(i18n.global.t('activities.heatmap.error.description'))
  })

  it('reads nothing for the years a date field holds while one is typed', async () => {
    answer(() => Promise.resolve(EMPTY))
    const wrapper = await mountView()
    const before = heatmapPaths().length

    for (const typed of ['0002-05-01', '0020-05-01', '0202-05-01', '2026-05-01']) {
      await wrapper.find('#heatmap-start-date').setValue(typed)
      await vi.advanceTimersByTimeAsync(100)
    }
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    const paths = heatmapPaths().slice(before)
    expect(paths).toHaveLength(1)
    expect(new URLSearchParams(paths[0]!.split('?')[1]).get('start_date')).toBe('2026-05-01')
  })

  it('explains dates in the wrong order and reads nothing for them', async () => {
    route.query = { startDate: '2026-05-01' }
    answer(() => Promise.resolve(EMPTY))
    const wrapper = await mountView()
    const before = heatmapPaths().length
    const message = i18n.global.t('activities.heatmap.filters.invalidDates')
    expect(wrapper.text()).not.toContain(message)

    await wrapper.find('#heatmap-end-date').setValue('2026-04-01')
    await vi.advanceTimersByTimeAsync(300)
    await flushPromises()

    expect(wrapper.text()).toContain(message)
    expect(heatmapPaths()).toHaveLength(before)
  })

  it('leaves unusable dates in the URL out of the first read', async () => {
    route.query = { type: 'run', startDate: '2026-05-01', endDate: '2026-04-01' }
    answer(() => Promise.resolve(EMPTY))

    const wrapper = await mountView()

    const search = new URLSearchParams(heatmapPaths()[0]!.split('?')[1])
    expect(search.get('type')).toBe('run')
    expect(search.has('start_date') || search.has('end_date')).toBe(false)
    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.filters.invalidDates'))
  })

  it('shows the own activities first and reads the others too once asked', async () => {
    answer(() => Promise.resolve(EMPTY))
    const wrapper = await mountView()

    expect(lastSearch().get('scope')).toBe('mine')
    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.explanation'))

    await pickScope(wrapper, 'visible')

    expect(lastSearch().get('scope')).toBe('visible')
    expect(replace).toHaveBeenLastCalledWith({ query: { scope: 'visible' } })
    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.explanationVisible'))
    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.emptyVisible'))

    await pickScope(wrapper, 'mine')

    expect(replace).toHaveBeenLastCalledWith({ query: {} })
    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.empty'))
  })

  it.each([
    ['visible', 'visible'],
    ['following', 'mine'],
  ])('reads the scope %s in the URL as %s', async (inUrl, scope) => {
    route.query = { scope: inUrl }
    answer(() => Promise.resolve(EMPTY))

    await mountView()

    expect(lastSearch().get('scope')).toBe(scope)
  })

  it('offers the own types, and every type but the virtual ones for the activities of others', async () => {
    answer(() => Promise.resolve(EMPTY))
    const wrapper = await mountView()

    expect(offeredTypes(wrapper).sort()).toEqual(['ride', 'run'])

    await pickScope(wrapper, 'visible')

    expect(offeredTypes(wrapper)).toEqual(expect.arrayContaining(['hike', 'ride', 'run']))
    expect(offeredTypes(wrapper)).not.toContain('virtual_ride')

    // A type the user never recorded stays picked, and shown, back on their own activities.
    await wrapper.find('#heatmap-type-filter').setValue('hike')
    await pickScope(wrapper, 'mine')

    expect(offeredTypes(wrapper).sort()).toEqual(['hike', 'ride', 'run'])
    expect(lastSearch().get('type')).toBe('hike')
  })

  it('keeps the view when the scope changes, unless nothing was fitted yet', async () => {
    const bounds = { south: 38.6, west: -9.2, north: 38.8, east: -9.0 }
    let ownBounds: typeof bounds | null = bounds
    vi.mocked(apiFetch).mockImplementation((path: string) =>
      Promise.resolve(
        path.startsWith('/activities/heatmap')
          ? { ...EMPTY, bounds: path.includes('scope=mine') ? ownBounds : bounds }
          : { run: 'Run' },
      ),
    )
    const fitted = await mountView()
    expect(fitBounds).toHaveBeenCalledTimes(1)
    await pickScope(fitted, 'visible')
    expect(fitBounds).toHaveBeenCalledTimes(1)

    fitBounds.mockClear()
    ownBounds = null
    const unfitted = await mountView()
    expect(fitBounds).not.toHaveBeenCalled()
    await pickScope(unfitted, 'visible')
    expect(fitBounds).toHaveBeenCalledTimes(1)
  })

  it('gives the map the size of the cells with the cells', async () => {
    answer(() =>
      Promise.resolve({
        ...EMPTY,
        cell_size_px: 32,
        max_count: 1,
        cells: [{ latitude: 38.7, longitude: -9.1, count: 1 }],
      }),
    )

    const wrapper = await mountView()

    expect(wrapper.findComponent(MapStub).props('cellSizePx')).toBe(32)
  })
})
