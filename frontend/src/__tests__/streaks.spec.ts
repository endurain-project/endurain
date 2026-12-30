import { beforeEach, describe, expect, it, vi } from 'vitest'

import { mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import WeeklyStreakCard from '@/features/home/components/WeeklyStreakCard.vue'
import WeeklyStreakCompactCard from '@/features/home/components/WeeklyStreakCompactCard.vue'
import {
  fetchMyWeeklyStreak,
  fetchStreakSettings,
  mapWeeklyStreak,
  updateStreakSettings,
} from '@/features/streaks/services/streaks'
import { authedPinia } from './fixtures/authedPinia'
import { streakDto, weekDays } from './fixtures/streak'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const settingsDto = {
  id: '00000000-0000-4000-8000-000000000001',
  user_id: '00000000-0000-4000-8000-000000000002',
  enabled: true,
  target_unit: 'days',
  min_per_week: 3,
  activity_types: ['run'],
  version: 4,
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

/** The plugins a streak component needs. */
const plugins = () => [
  i18n,
  authedPinia(),
  [VueQueryPlugin, { queryClient: new QueryClient() }] as [typeof VueQueryPlugin, object],
]

function mountCard(props: InstanceType<typeof WeeklyStreakCard>['$props']) {
  return mount(WeeklyStreakCard, { props, global: { plugins: plugins() } })
}

function mountCompact(props: InstanceType<typeof WeeklyStreakCompactCard>['$props']) {
  return mount(WeeklyStreakCompactCard, { props, global: { plugins: plugins() } })
}

/** The words of each day of the current week, as a screen reader reads them. */
const dayLabels = (wrapper: VueWrapper) =>
  wrapper.findAll('[data-testid="streak-days"] li .sr-only').map((label) => label.text())

describe('streak service', () => {
  it('reads the streak and maps every field', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(streakDto())

    const streak = await fetchMyWeeklyStreak()

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe('/profile/streak')
    expect(streak).toEqual({
      currentStreakWeeks: 5,
      longestStreakWeeks: 9,
      longestStreakStartDate: '2024-09-02',
      longestStreakEndDate: '2024-10-28',
      today: '2025-03-16',
      currentWeekDays: expect.any(Array) as unknown,
      currentWeekCount: 2,
      isCurrentWeekMet: false,
      isAtRisk: true,
      targetUnit: 'days',
      minPerWeek: 3,
      recentWeeks: expect.any(Array) as unknown,
    })
    expect(streak?.currentWeekDays.slice(0, 2)).toEqual([
      { date: '2025-03-10', activityCount: 1, activityType: 'run' },
      { date: '2025-03-11', activityCount: 0, activityType: null },
    ])
    expect(streak?.recentWeeks).toHaveLength(12)
    expect(streak?.recentWeeks[11]).toEqual({
      startDate: '2025-03-10',
      count: 2,
      isMet: false,
    })
  })

  it('reads no streak while it is off', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(null)

    expect(await fetchMyWeeklyStreak()).toBeNull()
  })

  it('reads the settings with their version', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(settingsDto)

    expect(await fetchStreakSettings()).toEqual({
      enabled: true,
      targetUnit: 'days',
      minPerWeek: 3,
      activityTypes: ['run'],
      version: 4,
    })
    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe('/profile/streak-settings')
  })

  it('replaces the settings under the version they were read at', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ ...settingsDto, version: 5 })

    const stored = await updateStreakSettings({
      enabled: true,
      targetUnit: 'days',
      minPerWeek: 3,
      activityTypes: ['run'],
      version: 4,
    })

    const [path, options] = vi.mocked(apiFetch).mock.calls[0]!
    expect(path).toBe('/profile/streak-settings')
    expect(options).toMatchObject({ method: 'PUT', headers: { 'If-Match': '"4"' } })
    expect(JSON.parse(options?.body as string)).toEqual({
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: ['run'],
    })
    expect(stored.version).toBe(5)
  })
})

describe('WeeklyStreakCard', () => {
  it('shows the streak, the progress of the week in days and the last 12 weeks', () => {
    const wrapper = mountCard({ streak: mapWeeklyStreak(streakDto()) })

    expect(wrapper.find('[data-testid="streak-current"]').text()).toBe('5 weeks')
    expect(wrapper.find('[data-testid="streak-week"]').text()).toBe('2 of 3 days this week')
    expect(wrapper.find('[data-testid="streak-at-risk"]').text()).toBe(
      '1 more active day this week keeps your streak',
    )
    expect(wrapper.findAll('[data-testid="streak-days"] li')).toHaveLength(7)
    expect(wrapper.findAll('ol[aria-label="Recent weeks"] li')).toHaveLength(12)
    expect(wrapper.text()).toContain('Longest streak: 9 weeks')
    expect(wrapper.text()).not.toContain('Personal best')
  })

  it('does not tell a viewer what the owner still needs', () => {
    const wrapper = mountCard({ streak: mapWeeklyStreak(streakDto()), isOtherUser: true })

    expect(wrapper.find('[data-testid="streak-at-risk"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="streak-week"]').text()).toBe('2 of 3 days this week')
  })

  it('keeps the progress within the target when the week went past it', () => {
    const wrapper = mountCard({
      streak: mapWeeklyStreak(
        streakDto({
          current_week_count: 5,
          is_current_week_met: true,
          is_at_risk: false,
        }),
      ),
    })

    const progress = wrapper.find('[role="progressbar"]')
    expect(progress.attributes()).toMatchObject({ 'aria-valuenow': '3', 'aria-valuemax': '3' })
    expect(wrapper.find('[data-testid="streak-week"]').text()).toBe(
      'Done for this week: 5 active days',
    )
  })

  it('words a streak that counts activities in activities', () => {
    const wrapper = mountCard({
      streak: mapWeeklyStreak(
        streakDto({ target_unit: 'activities', min_per_week: 12, current_week_count: 10 }),
      ),
    })

    expect(wrapper.find('[data-testid="streak-week"]').text()).toBe('10 of 12 activities this week')
    expect(wrapper.find('[data-testid="streak-at-risk"]').text()).toBe(
      '2 more activities this week keep your streak',
    )
    expect(wrapper.find('ol[aria-label="Recent weeks"] li:nth-child(11)').text()).toMatch(
      /3 activities, target reached$/,
    )
    expect(wrapper.find('[role="progressbar"]').attributes('aria-valuemax')).toBe('12')
  })

  it('marks a running streak that is the longest one', () => {
    const wrapper = mountCard({
      streak: mapWeeklyStreak(streakDto({ longest_streak_weeks: 5 })),
    })

    expect(wrapper.text()).toContain('Personal best')
  })

  it('invites a user without a streak to start one', () => {
    const wrapper = mountCard({
      streak: mapWeeklyStreak(
        streakDto({
          current_streak_weeks: 0,
          longest_streak_weeks: 0,
          longest_streak_start_date: null,
          longest_streak_end_date: null,
          is_at_risk: false,
        }),
      ),
    })

    expect(wrapper.text()).toContain('No streak yet. Log an activity to start one!')
    expect(wrapper.text()).not.toContain('Personal best')
  })

  it.each([
    ['until the streak is read', { streak: undefined }],
    ['while the streak is off', { streak: null }],
    ['when a streak that is off cannot be read again', { streak: null, isError: true }],
  ])('shows nothing %s', (_when, props) => {
    expect(mountCard(props).find('[data-testid="weekly-streak"]').exists()).toBe(false)
  })

  it('offers a retry when the streak cannot be read', async () => {
    const wrapper = mountCard({ streak: undefined, isError: true })

    expect(wrapper.find('[role="alert"]').text()).toContain("Couldn't load your streak")
    await wrapper.find('button').trigger('click')

    expect(wrapper.emitted('retry')).toHaveLength(1)
  })
})

describe('WeeklyStreakCompactCard', () => {
  it('shows the streak, the week and what it still needs', () => {
    const wrapper = mountCompact({ streak: mapWeeklyStreak(streakDto()) })

    expect(wrapper.find('[data-testid="streak-current"]').text()).toBe('5 weeks')
    expect(wrapper.find('[data-testid="streak-week"]').text()).toBe('2 of 3 days this week')
    expect(wrapper.find('[data-testid="streak-at-risk"]').text()).toBe(
      '1 more active day this week keeps your streak',
    )
    expect(wrapper.findAll('[data-testid="streak-days"] li')).toHaveLength(7)
  })

  it('fills the ring in colour for a user without a streak', () => {
    const wrapper = mountCompact({
      streak: mapWeeklyStreak(streakDto({ current_streak_weeks: 0, is_at_risk: false })),
    })

    expect(wrapper.find('[data-testid="streak-current"]').text()).toBe('0 weeks')
    const ring = wrapper.find('[data-testid="streak-ring-progress"]')
    expect(parseFloat(ring.attributes('stroke-dasharray')!)).toBeCloseTo(66.67, 1)
    expect(ring.classes()).toContain('text-primary')
  })

  it('leaves the ring empty before the first activity of the week', () => {
    const wrapper = mountCompact({
      streak: mapWeeklyStreak(
        streakDto({ current_week_count: 0, current_week_days: weekDays({}) }),
      ),
    })

    expect(wrapper.find('[data-testid="streak-ring-progress"]').exists()).toBe(false)
  })

  it.each([
    ['teal while the streak runs', { is_at_risk: false }, 'text-primary'],
    ['a warning while it is at risk', {}, 'text-warning'],
    [
      'green once the week is done',
      { is_at_risk: false, is_current_week_met: true, current_week_count: 3 },
      'text-goal',
    ],
  ])('colours the ring %s', (_state, overrides, expected) => {
    const wrapper = mountCompact({ streak: mapWeeklyStreak(streakDto(overrides)) })

    expect(wrapper.find('[data-testid="streak-ring-progress"]').classes()).toContain(expected)
  })

  it('does not promise that a target out of reach keeps the streak', () => {
    const outOfReach = { min_per_week: 4, current_week_count: 2 }
    const days = mountCompact({ streak: mapWeeklyStreak(streakDto(outOfReach)) })
    const activities = mountCompact({
      streak: mapWeeklyStreak(streakDto({ ...outOfReach, target_unit: 'activities' })),
    })

    expect(days.find('[data-testid="streak-at-risk"]').exists()).toBe(false)
    expect(activities.find('[data-testid="streak-at-risk"]').text()).toBe(
      '2 more activities this week keep your streak',
    )
  })

  it.each([
    ['until the streak is read', { streak: undefined }],
    ['while the streak is off', { streak: null }],
    ['when a streak that is off cannot be read again', { streak: null, isError: true }],
  ])('shows nothing %s', (_when, props) => {
    expect(mountCompact(props).find('[data-testid="weekly-streak-compact"]').exists()).toBe(false)
  })

  it('offers a retry when the streak cannot be read', async () => {
    const wrapper = mountCompact({ streak: undefined, isError: true })

    expect(wrapper.text()).toContain("Couldn't load your streak")
    await wrapper.find('button').trigger('click')

    expect(wrapper.emitted('retry')).toHaveLength(1)
  })
})

describe('the days of the current week', () => {
  const mountDays = () =>
    mountCompact({
      streak: mapWeeklyStreak(
        streakDto({
          today: '2025-03-13',
          current_week_days: weekDays({
            10: { activity_count: 1, activity_type: 'run' },
            12: { activity_count: 2, activity_type: 'ride' },
          }),
        }),
      ),
    })

  it('says what was done on each day, and nothing of the days to come', () => {
    expect(dayLabels(mountDays())).toEqual([
      'Monday: Run',
      'Tuesday: no activity',
      'Wednesday: 2 activities, latest: Ride',
      'Thursday: no activity',
      'Friday',
      'Saturday',
      'Sunday',
    ])
  })

  it('shows the sport in its colour on an active day, and the date on the others', () => {
    const days = mountDays().findAll('[data-testid="streak-days"] li')

    expect(days[0]!.find('.bg-activity-running-bg svg').exists()).toBe(true)
    expect(days[1]!.text()).toContain('11')
    expect(days[1]!.find('svg').exists()).toBe(false)
    expect(days[2]!.find('.bg-activity-cycling-bg').text()).toBe('2')
  })

  it('marks today', () => {
    const today = mountDays().findAll('li[aria-current="date"]')

    expect(today.map((day) => day.find('.sr-only').text())).toEqual(['Thursday: no activity'])
  })
})
