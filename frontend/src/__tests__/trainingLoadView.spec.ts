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
  return { date, load, by_type: [], fitness, fatigue, form }
}

/** The members that say how much of the window is left out; none of it unless a test says so. */
const open = { locked_through: null, detail_days: null }

/** The week and the trend of an athlete without any load. */
const noWeek = {
  detail_locked: false,
  load: 0,
  change_percent: null,
  previous_loads: [],
}
const noTrend = { detail_locked: false, change_percent: null, average_load: null }

/** The week and the trend of an account whose limit hides a day they read. */
const lockedWeek = { ...noWeek, detail_locked: true, load: null, previous_loads: null }
const lockedTrend = { ...noTrend, detail_locked: true }

/**
 * Serves the load series and the load settings the page reads. The series says it is updating for the first
 * `updatingReads` reads. `week` and `trend` replace fields of those of an athlete without any load.
 */
function serve(
  days: unknown[] = [],
  updatingReads = 0,
  locked: object = open,
  week: Partial<Record<keyof typeof noWeek, number | number[] | boolean | null>> = {},
  trend: Partial<Record<keyof typeof noTrend, number | boolean | null>> = {},
) {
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
        week: { ...noWeek, ...week },
        trend: { ...noTrend, ...trend },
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

type View = Awaited<ReturnType<typeof mountView>>

/** The lines of a tile, from its label down; empty when the tile is not on the page. */
function tileLines(wrapper: View, tile: 'week' | 'trend'): string[] {
  return wrapper
    .findAll(`[data-testid="training-load-recent-${tile}"] p`)
    .map((line) => line.text())
}

/** The bars of one side of the drawing, from left to right: the load above each and its height in percent. */
function weekBars(wrapper: View, side: 'previous' | 'current') {
  return wrapper
    .findAll<HTMLElement>(`[data-testid="training-load-week-${side}"] [style*="height"]`)
    .map(({ element }) => ({
      load: element.parentElement!.textContent.trim(),
      height: Number.parseFloat(element.style.height),
    }))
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

  describe('the last 7 days and the 4-week trend', () => {
    const days = [loadDay('2026-03-10', 80, 20, 40, -3)]

    it('shows both changes with a sign, and the loads they stand on', async () => {
      serve(
        days,
        0,
        open,
        { load: 312.4, change_percent: 8.3, previous_loads: [241, 330.5] },
        { change_percent: -12.4, average_load: 42.4 },
      )

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')).toEqual([
        'Last 7 days',
        '+8%',
        'up to yesterday · load 312',
      ])
      expect(tileLines(wrapper, 'trend')).toEqual([
        '4-week trend',
        '-12%',
        '6-week average: 42 a day',
      ])
    })

    it.each([0, -0, -0.3, 0.4])('shows a change of %s as zero, without a sign', async (change) => {
      serve(
        days,
        0,
        open,
        { load: 300, change_percent: change },
        { change_percent: change, average_load: 42 },
      )

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')[1]).toBe('0%')
      expect(tileLines(wrapper, 'trend')[1]).toBe('0%')
    })

    it('shows a week of full rest as a change, not as a load', async () => {
      serve(days, 0, open, { load: 0, change_percent: -100, previous_loads: [200, 400] })

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')).toEqual([
        'Last 7 days',
        '-100%',
        'up to yesterday · load 0',
      ])
    })

    it.each([
      { name: 'rise', change: 30 },
      { name: 'fall', change: -30 },
    ])('shows a $name in the neutral color', async ({ change }) => {
      serve(
        days,
        0,
        open,
        { load: 300, change_percent: change },
        { change_percent: change, average_load: 42 },
      )

      const wrapper = await mountView()

      for (const tile of ['week', 'trend']) {
        const value = wrapper.findAll(`[data-testid="training-load-recent-${tile}"] p`)[1]
        const colors = value?.classes().filter((name) => name.startsWith('text-'))
        expect(colors).toEqual(['text-metric', 'text-foreground'])
      }
    })

    it('shows the numbers of the new read once the series is current', async () => {
      vi.useFakeTimers()
      try {
        serve(
          days,
          1,
          open,
          { load: 300, change_percent: 8 },
          { change_percent: 5, average_load: 42 },
        )
        const wrapper = await mountView()
        expect(tileLines(wrapper, 'week')[1]).toBe('+8%')
        expect(tileLines(wrapper, 'trend')[1]).toBe('+5%')

        serve(
          days,
          0,
          open,
          { load: 200, change_percent: -20 },
          { change_percent: -3, average_load: 38 },
        )
        await vi.advanceTimersByTimeAsync(LOAD_UPDATING_POLL_MS)
        await flushPromises()

        expect(tileLines(wrapper, 'week')).toEqual([
          'Last 7 days',
          '-20%',
          'up to yesterday · load 200',
        ])
        expect(tileLines(wrapper, 'trend')).toEqual([
          '4-week trend',
          '-3%',
          '6-week average: 38 a day',
        ])
      } finally {
        vi.useRealTimers()
      }
    })

    it('shows the load alone, and no trend, with too little history', async () => {
      serve(days, 0, open, { load: 312.4 })

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')).toEqual(['Last 7 days', '312'])
      expect(tileLines(wrapper, 'trend')).toEqual(['4-week trend', '–'])
      expect(wrapper.find('[data-testid="training-load-week-bars"]').exists()).toBe(false)
    })

    it('says how far back the detail goes in place of numbers that read older days', async () => {
      serve(days, 0, { locked_through: '2026-03-09', detail_days: 28 }, lockedWeek, lockedTrend)

      const wrapper = await mountView()

      const message = 'Detail is available for the last 28 days'
      expect(tileLines(wrapper, 'week')).toEqual(['Last 7 days', '–', message])
      expect(tileLines(wrapper, 'trend')).toEqual(['4-week trend', '–', message])
      expect(wrapper.find('[data-testid="training-load-week-bars"]').exists()).toBe(false)
    })

    it('shows no message when the answer does not say how far back it goes', async () => {
      serve(days, 0, open, lockedWeek, lockedTrend)

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')).toEqual(['Last 7 days', '–'])
      expect(tileLines(wrapper, 'trend')).toEqual(['4-week trend', '–'])
      expect(wrapper.find('[data-testid="training-load-week-bars"]').exists()).toBe(false)
    })

    it('blames no limit for a trend that a short history cannot give', async () => {
      serve(days, 0, { locked_through: '2026-03-09', detail_days: 25 }, { load: 312.4 })

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')).toEqual(['Last 7 days', '312'])
      expect(tileLines(wrapper, 'trend')).toEqual(['4-week trend', '–'])
    })

    it.each([
      {
        name: 'a week among the previous ones',
        load: 300,
        weeks: [100, 400, 250, 200],
        heights: [25, 100, 62.5, 50],
        current: 75,
      },
      {
        name: 'a week above the previous ones',
        load: 500,
        weeks: [100, 400, 250, 200],
        heights: [20, 80, 50, 40],
        current: 100,
      },
      {
        name: '7 days without load',
        load: 0,
        weeks: [100, 400, 250, 200],
        heights: [25, 100, 62.5, 50],
        current: 0,
      },
      {
        name: 'a previous week without load',
        load: 300,
        weeks: [100, 0, 400, 200],
        heights: [25, 0, 100, 50],
        current: 75,
      },
      {
        name: 'no load at all',
        load: 0,
        weeks: [0, 0, 0, 0],
        heights: [0, 0, 0, 0],
        current: 0,
      },
      {
        name: 'a return after a break',
        load: 90,
        weeks: [0, 0, 0, 0],
        heights: [0, 0, 0, 0],
        current: 100,
      },
      {
        name: '3 previous weeks',
        load: 300,
        weeks: [100, 400, 200],
        heights: [25, 100, 50],
        current: 75,
      },
      { name: '2 previous weeks', load: 300, weeks: [100, 400], heights: [25, 100], current: 75 },
      { name: '1 previous week', load: 300, weeks: [400], heights: [100], current: 75 },
    ])('draws $name to one scale from zero', async ({ load, weeks, heights, current }) => {
      serve(days, 0, open, { load, previous_loads: weeks })

      const wrapper = await mountView()

      expect(weekBars(wrapper, 'previous')).toEqual(
        weeks.map((week, index) => ({ load: String(week), height: heights[index] })),
      )
      expect(weekBars(wrapper, 'current')).toEqual([{ load: String(load), height: current }])
    })

    it('keeps the load of the 7 days beside the bars when there is no change to show', async () => {
      serve(days, 0, open, { load: 90, previous_loads: [0, 0, 0, 0] })

      const wrapper = await mountView()

      expect(tileLines(wrapper, 'week')).toEqual(['Last 7 days', '90'])
      expect(wrapper.find('[data-testid="training-load-week-bars"]').exists()).toBe(true)
    })

    it('draws the loads themselves and writes them as whole numbers', async () => {
      serve(days, 0, open, { load: 1250, previous_loads: [99.6, 100.4, 1000] })

      const wrapper = await mountView()

      const [first, second, third] = weekBars(wrapper, 'previous')
      expect([first!.load, second!.load, third!.load]).toEqual(['100', '100', '1,000'])
      expect(first!.height).toBeCloseTo(7.968, 3)
      expect(second!.height).toBeCloseTo(8.032, 3)
      expect(weekBars(wrapper, 'current')).toEqual([{ load: '1,250', height: 100 }])
    })

    it('keeps a line for a load of 0, and every load on top of its bar', async () => {
      serve(days, 0, open, { load: 0, previous_loads: [0, 400, 100] })

      const wrapper = await mountView()

      const bars = wrapper.findAll<HTMLElement>(
        '[data-testid="training-load-week-bars"] [style*="height"]',
      )
      expect(bars).toHaveLength(4)
      for (const bar of bars) {
        expect(bar.classes()).toContain('min-h-0.5')
        const load = bar.element.parentElement!.querySelector<HTMLElement>('[style*="bottom"]')
        expect(load?.style.bottom).toBe(bar.element.style.height)
      }
    })

    it('puts the weeks there are next to the 7 days, in places of a quarter of the group', async () => {
      serve(days, 0, open, { load: 300, previous_loads: [100, 400] })

      const wrapper = await mountView()

      const group = wrapper.get('[data-testid="training-load-week-previous"] ol')
      expect(group.classes()).toEqual(expect.arrayContaining(['flex', 'justify-end']))
      const places = group.findAll('li')
      expect(places).toHaveLength(2)
      for (const place of places) {
        expect(place.classes()).toEqual(expect.arrayContaining(['w-1/4', 'shrink-0']))
      }
    })

    it('colors the bar of the 7 days alone, and no number or label', async () => {
      serve(days, 0, open, { load: 300, previous_loads: [100, 400] })

      const wrapper = await mountView()

      const drawing = wrapper.get('[data-testid="training-load-week-bars"]')
      const colored = drawing.findAll('[class*="brand"]')
      expect(colored).toHaveLength(1)
      expect(colored[0]!.classes()).toContain('bg-brand')
      expect(colored[0]!.attributes('style')).toContain('height')
      expect(
        wrapper
          .get('[data-testid="training-load-week-current"]')
          .element.contains(colored[0]!.element),
      ).toBe(true)
    })

    it('draws no line under the bars', async () => {
      serve(days, 0, open, { load: 300, previous_loads: [100, 400] })

      const wrapper = await mountView()

      const drawing = wrapper.get('[data-testid="training-load-week-bars"]')
      expect(drawing.findAll('[class*="border"]')).toHaveLength(0)
    })

    it('reads the loads to assistive technology by group, without the labels twice', async () => {
      serve(days, 0, open, { load: 300, previous_loads: [100, 400] })

      const wrapper = await mountView()

      const previous = wrapper.get('[data-testid="training-load-week-previous"]')
      const current = wrapper.get('[data-testid="training-load-week-current"]')
      expect(previous.get('ol').attributes('aria-label')).toBe('Previous 4 weeks')
      expect(current.attributes('role')).toBe('group')
      expect(current.attributes('aria-label')).toBe('Last 7 days')
      for (const [side, label, loads] of [
        [previous, 'Previous 4 weeks', ['100', '400']],
        [current, 'Last 7 days', ['300']],
      ] as const) {
        const hidden = side.findAll('[aria-hidden="true"]').map((part) => part.text())
        expect(hidden.filter((text) => text !== '')).toEqual([label])
        const read = side
          .findAll<HTMLElement>('[style*="bottom"]')
          .filter(({ element }) => !element.closest('[aria-hidden="true"]'))
        expect(read.map((load) => load.text())).toEqual(loads)
      }
    })

    it.each([
      { name: 'a previous week', week: { load: 300, previous_loads: [] } },
      { name: 'the detail', week: lockedWeek },
    ])('draws nothing without $name', async ({ week }) => {
      serve(days, 0, open, week)

      const wrapper = await mountView()

      const tile = wrapper.get('[data-testid="training-load-recent-week"]')
      expect(tile.findAll('[data-testid^="training-load-week-"]')).toEqual([])
      expect(tile.text()).not.toContain('Previous 4 weeks')
    })

    it('shows neither when the window has no load', async () => {
      serve([loadDay('2026-03-10', 0, 0, 0, 0)], 0, open, { load: 300 })

      const wrapper = await mountView()

      expect(wrapper.find('[data-testid="training-load-empty"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="training-load-recent"]').exists()).toBe(false)
    })
  })

  it('shows the error state when the series fails to load', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.load.error.title'))
  })
})
