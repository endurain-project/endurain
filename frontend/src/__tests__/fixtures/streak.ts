import type { WeeklyStreakDto } from '@/features/streaks/types'

/** The first day of each of the last 12 weeks, oldest first, ending with Monday 10 March 2025. */
const WEEK_STARTS = Array.from({ length: 12 }, (_, index) =>
  new Date(Date.UTC(2025, 2, 10 - 7 * (11 - index))).toISOString().slice(0, 10),
)

/** What was done on the active days of the week from Monday 10 to Sunday 16 March 2025. */
type ActiveDays = Record<number, Pick<WeekDayDto, 'activity_count' | 'activity_type'>>

type WeekDayDto = WeeklyStreakDto['current_week_days'][number]

/**
 * The seven days of the fixture's current week.
 *
 * @param active - The active days, by the day of the month.
 * @returns The days, Monday 10 March 2025 first.
 */
export function weekDays(active: ActiveDays): WeekDayDto[] {
  return Array.from({ length: 7 }, (_, index) => ({
    local_date: `2025-03-${10 + index}`,
    ...(active[10 + index] ?? { activity_count: 0, activity_type: null }),
  }))
}

/**
 * A streak payload: five weeks in a row on a target of three days. This week has two, a run on Monday and a ride on
 * Wednesday, and today, its Sunday, is the last day for the third.
 *
 * @param overrides - Fields to replace.
 * @returns The payload.
 */
export function streakDto(overrides: Partial<WeeklyStreakDto> = {}): WeeklyStreakDto {
  return {
    current_streak_weeks: 5,
    current_streak_start_date: '2025-02-03',
    longest_streak_weeks: 9,
    longest_streak_start_date: '2024-09-02',
    longest_streak_end_date: '2024-10-28',
    current_week_start_date: '2025-03-10',
    today: '2025-03-16',
    current_week_days: weekDays({
      10: { activity_count: 1, activity_type: 'run' },
      12: { activity_count: 1, activity_type: 'ride' },
    }),
    current_week_count: 2,
    is_current_week_met: false,
    is_at_risk: true,
    target_unit: 'days',
    min_per_week: 3,
    recent_weeks: WEEK_STARTS.map((start, index) => ({
      start_date: start,
      count: index >= 6 && index < 11 ? 3 : index === 11 ? 2 : 0,
      is_met: index >= 6 && index < 11,
    })),
    ...overrides,
  }
}
