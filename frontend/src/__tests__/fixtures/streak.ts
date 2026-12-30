import type { WeeklyStreakDto } from '@/features/streaks/types'

/** The first day of each of the last 12 weeks, oldest first, ending with Monday 10 March 2025. */
const WEEK_STARTS = Array.from({ length: 12 }, (_, index) =>
  new Date(Date.UTC(2025, 2, 10 - 7 * (11 - index))).toISOString().slice(0, 10),
)

/**
 * A streak payload: five weeks in a row on a target of three days, two of them reached this week.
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
    current_week_active_day_count: 2,
    is_current_week_met: false,
    is_at_risk: true,
    min_active_days_per_week: 3,
    recent_weeks: WEEK_STARTS.map((start, index) => ({
      start_date: start,
      active_day_count: index >= 6 && index < 11 ? 3 : index === 11 ? 2 : 0,
      is_met: index >= 6 && index < 11,
    })),
    ...overrides,
  }
}
