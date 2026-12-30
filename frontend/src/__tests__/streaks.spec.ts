import { beforeEach, describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import WeeklyStreakCard from '@/features/streaks/components/WeeklyStreakCard.vue'
import WeeklyStreakLine from '@/features/streaks/components/WeeklyStreakLine.vue'
import {
  fetchMyWeeklyStreak,
  fetchStreakSettings,
  mapWeeklyStreak,
  updateStreakSettings,
} from '@/features/streaks/services/streaks'
import { authedPinia } from './fixtures/authedPinia'
import { streakDto } from './fixtures/streak'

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

function mountLine(props: InstanceType<typeof WeeklyStreakLine>['$props']) {
  return mount(WeeklyStreakLine, { props, global: { plugins: plugins() } })
}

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
      currentWeekCount: 2,
      isCurrentWeekMet: false,
      isAtRisk: true,
      targetUnit: 'days',
      minPerWeek: 3,
      recentWeeks: expect.any(Array) as unknown,
    })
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
    expect(wrapper.findAll('ol li')).toHaveLength(12)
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
    expect(wrapper.find('ol li:nth-child(11)').text()).toMatch(/3 activities, target reached$/)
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

describe('WeeklyStreakLine', () => {
  it('shows the streak and the week in one line, and says that it is at risk', () => {
    const wrapper = mountLine({ streak: mapWeeklyStreak(streakDto()) })

    expect(wrapper.text()).toContain('5 weeks · 2 of 3 days this week')
    expect(wrapper.findAll('.sr-only').map((element) => element.text())).toContain(
      '1 more active day this week keeps your streak',
    )
  })

  it('shows the week of a user without a streak', () => {
    const wrapper = mountLine({
      streak: mapWeeklyStreak(
        streakDto({
          current_streak_weeks: 0,
          current_week_count: 1,
          is_at_risk: false,
        }),
      ),
    })

    expect(wrapper.text()).toContain('No streak yet · 1 of 3 days this week')
  })

  it.each([
    ['until the streak is read', { streak: undefined }],
    ['while the streak is off', { streak: null }],
    ['when a streak that is off cannot be read again', { streak: null, isError: true }],
  ])('shows nothing %s', (_when, props) => {
    expect(mountLine(props).find('[data-testid="weekly-streak-line"]').exists()).toBe(false)
  })

  it('offers a retry when the streak cannot be read', async () => {
    const wrapper = mountLine({ streak: undefined, isError: true })

    expect(wrapper.text()).toContain("Couldn't load your streak")
    await wrapper.find('button').trigger('click')

    expect(wrapper.emitted('retry')).toHaveLength(1)
  })
})
