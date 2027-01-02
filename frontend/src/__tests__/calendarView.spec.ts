import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, RouterLinkStub, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { Schemas } from '@/types'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import CalendarView from '@/features/calendar/views/CalendarView.vue'
import { activityUuid, userUuid } from '@/__tests__/fixtures/activity'
import { shiftDays } from '@/utils/datetime'

const { route, replace } = vi.hoisted(() => ({
  route: { query: {} as Record<string, unknown> },
  replace: vi.fn<(to: unknown) => Promise<void>>(() => Promise.resolve()),
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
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
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({
    data: ref({
      units: 'metric',
      weightUnits: 'metric',
      firstDayOfWeek: 'monday',
      timezone: 'UTC',
    }),
  }),
}))

type ActivityDto = Pick<
  Schemas['ActivitySummaryRead'],
  'id' | 'name' | 'activity_type' | 'start_time' | 'timezone' | 'is_hidden'
> & { user_id: string; distance: number; total_timer_time: number }

function activity(n: number, start: string, overrides: Partial<ActivityDto> = {}): ActivityDto {
  return {
    id: activityUuid(n),
    user_id: userUuid(7),
    name: `Activity ${n}`,
    activity_type: 'run',
    start_time: start,
    timezone: 'UTC',
    is_hidden: false,
    distance: 10000,
    total_timer_time: 3600,
    ...overrides,
  }
}

let activities: ActivityDto[]
let healthDetailDays: number | null
/** The first day the training load is served from, with how many days that is. */
let trainingLimit: { firstDay: string; days: number } | null
let lockedActivity: string | null
let failing: string | null
let fasts: Partial<Schemas['HealthFastingRead']>[]

function paths(prefix: string): string[] {
  return vi
    .mocked(apiFetch)
    .mock.calls.map(([path]) => path)
    .filter((path) => path.split('?')[0] === prefix)
}

/** Answers each read of the calendar: 80 of load on 22 December, eight hours of sleep on every day asked for. */
function answer(path: string): Promise<unknown> {
  const [route_, search] = path.split('?')
  const query = new URLSearchParams(search)
  if (route_ === failing) return Promise.reject(new Error('down'))
  if (route_ === '/activities') {
    const size = Number(query.get('num_records'))
    const page = Number(query.get('page_number'))
    const items = activities.slice((page - 1) * size, page * size)
    const next = page * size < activities.length ? page + 1 : null
    return Promise.resolve({ items, next, total: activities.length })
  }
  if (route_ === '/training/load') {
    const days = [
      { date: '2026-12-22', load: 80, by_type: [], fitness: 57, fatigue: 65, form: -6.4 },
      { date: '2026-12-24', load: 70, by_type: [], fitness: 58, fatigue: 66, form: -8 },
    ]
    const firstDay = trainingLimit?.firstDay
    return Promise.resolve({
      start_date: query.get('start_date'),
      end_date: '2026-12-30',
      days: firstDay ? days.filter(({ date }) => date >= firstDay) : days.slice(0, 1),
      updating: false,
      locked_through: firstDay ? shiftDays(firstDay, -1) : null,
      detail_days: trainingLimit?.days ?? null,
      week: {
        detail_locked: false,
        load: 0,
        change_percent: null,
        previous_loads: [],
      },
      trend: { detail_locked: false, change_percent: null, average_load: null },
    })
  }
  if (route_ === '/profile') {
    return Promise.resolve({ timezone: 'Asia/Tokyo', privacy: {} })
  }
  if (route_ === '/profile/limits') {
    return Promise.resolve({
      health_detail_days: healthDetailDays,
      activity_detail_days: trainingLimit?.days ?? null,
    })
  }
  if (route_ === '/health/sleep/chart') {
    return Promise.resolve({ bucket: 'day', points: [{ date: '2026-12-22', value: 28800 }] })
  }
  if (route_ === '/health/fasting') return Promise.resolve({ items: fasts, next: null })
  if (route_!.startsWith('/health/')) return Promise.resolve({ bucket: 'day', points: [] })
  if (route_ === '/training/load/activities') {
    const items = [
      { activity_id: activityUuid(2), detail_locked: false, load: 36, missing_thresholds: [] },
      { activity_id: activityUuid(1), detail_locked: false, load: 44, missing_thresholds: [] },
    ]
    return Promise.resolve({
      items: items.map((item) =>
        item.activity_id === lockedActivity ? { ...item, detail_locked: true, load: null } : item,
      ),
      next: null,
      total: items.length,
    })
  }
  return Promise.reject(new Error(`unexpected read of ${path}`))
}

let wrapper: VueWrapper | undefined

async function mountCalendar(): Promise<VueWrapper> {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  wrapper = mount(CalendarView, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
      stubs: { RouterLink: RouterLinkStub },
    },
  })
  await flushPromises()
  return wrapper
}

const day = (view: VueWrapper, date: string) => view.get(`[data-testid="calendar-day-${date}"]`)
const panel = (view: VueWrapper) => view.get('[data-testid="calendar-day-panel"]')

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-12-30T12:00:00') })
  localStorage.clear()
  route.query = {}
  replace.mockClear()
  activities = [activity(1, '2026-12-22T07:00:00Z'), activity(2, '2026-12-22T18:00:00Z')]
  healthDetailDays = null
  trainingLimit = null
  lockedActivity = null
  failing = null
  fasts = []
  vi.mocked(apiFetch).mockReset().mockImplementation(answer)
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.useRealTimers()
})

describe('CalendarView', () => {
  it('shows the activities and the chosen metrics of each day', async () => {
    const view = await mountCalendar()
    const cell = day(view, '2026-12-22')

    expect(cell.text()).toContain('Activity 1')
    expect(cell.text()).toContain('Activity 2')
    expect(cell.text()).toContain('80')
    expect(cell.text()).toContain('8:00 h')
    expect(day(view, '2026-12-21').text()).not.toContain('Activity')
    expect(cell.get('button').attributes('aria-label')).toContain('2 activities')
  })

  it('opens on today and lists the day picked, with its metrics', async () => {
    const view = await mountCalendar()

    expect(day(view, '2026-12-30').attributes('aria-current')).toBe('date')
    expect(panel(view).text()).toContain('Wednesday, December 30')
    expect(panel(view).text()).toContain('No activities on this day')

    await day(view, '2026-12-22').get('button').trigger('click')
    await flushPromises()

    expect(panel(view).text()).toContain('Tuesday, December 22')
    expect(panel(view).text()).toContain('Activity 1')
    expect(panel(view).text()).toContain('44')
    expect(panel(view).text()).toContain('57')
    expect(replace).toHaveBeenLastCalledWith({ query: { month: '2026-12', day: '2026-12-22' } })
  })

  it('reads the loads of the activities once for the whole month, not for each day picked', async () => {
    const view = await mountCalendar()
    const before = vi.mocked(apiFetch).mock.calls.length

    await day(view, '2026-12-22').get('button').trigger('click')
    await flushPromises()

    const rows = panel(view).findAll('li')
    expect(rows[0]!.text()).toMatch(/Activity 1.*44/)
    expect(rows[1]!.text()).toMatch(/Activity 2.*36/)
    expect(vi.mocked(apiFetch).mock.calls).toHaveLength(before)
    expect(paths('/training/load/activities')).toEqual([
      '/training/load/activities?start_date=2026-11-30&end_date=2027-01-03&num_records=200&page_number=1',
    ])
  })

  it('totals each week, without the activities hidden from everyone', async () => {
    activities.push(activity(3, '2026-12-23T07:00:00Z', { is_hidden: true }))
    const view = await mountCalendar()

    const week = view.findAll('[data-testid="calendar-week"]')[3]!
    expect(week.text()).toContain('2h 0m')
    expect(week.text()).toMatch(/Activities\s*2/)
    expect(week.text()).toMatch(/Training load\s*80/)
    expect(day(view, '2026-12-23').text()).toContain('Activity 3')
  })

  it('reads every activity of the month, past the size of one page', async () => {
    activities = Array.from({ length: 205 }, (_, n) =>
      activity(n + 1, n < 204 ? '2026-12-01T07:00:00Z' : '2026-12-24T07:00:00Z'),
    )
    const view = await mountCalendar()

    expect(paths('/activities')).toHaveLength(2)
    expect(day(view, '2026-12-24').text()).toContain('Activity 205')
    expect(day(view, '2026-12-01').text()).toContain('+202 more')
  })

  it('never asks for training load after today, which the server refuses', async () => {
    const view = await mountCalendar()
    expect(paths('/training/load')).toEqual(['/training/load?start_date=2026-11-30'])

    await view.get('[aria-label="Previous period"]').trigger('click')
    await flushPromises()

    expect(paths('/training/load')[1]).toBe(
      '/training/load?start_date=2026-10-26&end_date=2026-12-06',
    )
  })

  it('does not go past the current month', async () => {
    route.query = { month: '2027-05' }
    const view = await mountCalendar()

    expect(view.find('[data-testid="calendar-day-2026-12-15"]').exists()).toBe(true)
    expect(view.get('[aria-label="Next period"]').attributes('disabled')).toBeDefined()
  })

  it('reads the sensitive metrics only once they are chosen', async () => {
    const view = await mountCalendar()

    expect(paths('/health/poop/chart')).toEqual([])
    expect(paths('/health/fasting')).toEqual([])
    expect(paths('/profile')).toEqual([])
    expect(panel(view).text()).not.toContain('Bowel movements')
  })

  it('puts a fast on the day it started where the user lives', async () => {
    localStorage.setItem('endurain:calendarMetrics', JSON.stringify(['fasting']))
    fasts = [
      {
        id: activityUuid(9),
        fast_start_time: '2026-12-21T20:00:00Z',
        actual_duration_seconds: 57600,
        status: 'completed',
      },
    ]
    const view = await mountCalendar()

    expect(day(view, '2026-12-22').text()).toContain('16:00')
    expect(day(view, '2026-12-21').text()).not.toContain('16:00')
    expect(paths('/profile')).toEqual(['/profile'])
  })

  it('swaps metrics up to the most a day fits', async () => {
    const view = await mountCalendar()
    const picker = view.get('[data-testid="calendar-metrics"]')
    const pill = (label: string) => picker.findAll('button').find((b) => b.text() === label)!

    expect(pill('Steps').attributes('disabled')).toBeDefined()
    await pill('Form').trigger('click')
    expect(pill('Form').attributes('aria-pressed')).toBe('false')
    expect(pill('Steps').attributes('disabled')).toBeUndefined()
  })

  it('says that a day is out of reach instead of showing it as empty', async () => {
    healthDetailDays = 7
    const view = await mountCalendar()

    expect(day(view, '2026-12-22').find('[data-state="locked"]').exists()).toBe(true)
    expect(day(view, '2026-12-23').find('[data-state="locked"]').exists()).toBe(false)
    await day(view, '2026-12-22').get('button').trigger('click')
    expect(panel(view).text()).toContain('Health data is available for the last 7 days')
  })

  it('locks the training load of the days outside the limit and the total of their week', async () => {
    trainingLimit = { firstDay: '2026-12-23', days: 7 }
    lockedActivity = activityUuid(1)
    const view = await mountCalendar()

    expect(day(view, '2026-12-22').findAll('[data-state="locked"]')).toHaveLength(2)
    expect(day(view, '2026-12-22').text()).not.toContain('80')
    expect(day(view, '2026-12-24').find('[data-state="locked"]').exists()).toBe(false)
    expect(day(view, '2026-12-24').text()).toContain('70')
    const weeks = view.findAll('[data-testid="calendar-week"]')
    expect(weeks[3]!.text()).toMatch(/Training load\s*Not available for this day/)
    expect(weeks[4]!.text()).not.toContain('Not available for this day')

    await day(view, '2026-12-22').get('button').trigger('click')
    expect(panel(view).text().split('Detail is available for the last 7 days')).toHaveLength(2)
  })

  it('says that the load of an activity is out of reach on a day that is served', async () => {
    trainingLimit = { firstDay: '2026-12-22', days: 8 }
    lockedActivity = activityUuid(1)
    const view = await mountCalendar()
    await day(view, '2026-12-22').get('button').trigger('click')

    const rows = panel(view).findAll('li')
    expect(rows[0]!.text()).toMatch(/Load: Not available for this day/)
    expect(rows[1]!.text()).toContain('36')
    expect(rows[1]!.text()).not.toContain('Not available')
    expect(panel(view).text()).toContain('80')
    expect(panel(view).text()).toContain('Detail is available for the last 8 days')
  })

  it('does not pass off health days as empty when the limits could not be read', async () => {
    healthDetailDays = 7
    failing = '/profile/limits'
    const view = await mountCalendar()

    const alert = view.get('[data-testid="calendar-metrics-error"]')
    expect(alert.text()).toContain('Sleep')
    expect(alert.text()).not.toContain('Training load')
    expect(day(view, '2026-12-22').text()).toContain('80')

    failing = null
    await alert.get('button').trigger('click')
    await flushPromises()

    expect(view.find('[data-testid="calendar-metrics-error"]').exists()).toBe(false)
    expect(day(view, '2026-12-22').find('[data-state="locked"]').exists()).toBe(true)
  })

  it('names the metrics it could not load and keeps the rest', async () => {
    failing = '/health/sleep/chart'
    const view = await mountCalendar()

    expect(view.get('[data-testid="calendar-metrics-error"]').text()).toContain('Sleep')
    expect(day(view, '2026-12-22').text()).toContain('Activity 1')
  })

  it('offers a retry when the activities fail', async () => {
    failing = '/activities'
    const view = await mountCalendar()

    expect(view.text()).toContain("Couldn't load the calendar")
    failing = null
    await view
      .findAll('button')
      .find((b) => b.text() === 'Try again')!
      .trigger('click')
    await flushPromises()
    expect(day(view, '2026-12-22').text()).toContain('Activity 1')
  })
})
