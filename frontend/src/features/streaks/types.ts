import type { Schemas } from '@/types'

export type WeeklyStreakDto = Schemas['UserStreakRead']
export type StreakSettingsDto = Schemas['UserStreakSettingsRead']
export type StreakSettingsUpdateDto = Schemas['UserStreakSettingsUpdate']

/** The highest weekly target: an activity every day. */
export const DAYS_PER_WEEK = 7

/**
 * One week of a streak's history.
 *
 * @property startDate - First day of the week, as an ISO date.
 * @property activeDayCount - Days of the week with an activity that counts.
 * @property isMet - Whether the week reached the weekly target.
 */
export interface StreakWeek {
  startDate: string
  activeDayCount: number
  isMet: boolean
}

/**
 * A user's weekly streak.
 *
 * @property currentStreakWeeks - Weeks in a row that reached the target, up to now.
 * @property longestStreakWeeks - The longest run of weeks that reached the target.
 * @property longestStreakStartDate - First day of the longest streak's first week, or `null` without one.
 * @property longestStreakEndDate - First day of the longest streak's last week, or `null` without one.
 * @property currentWeekActiveDayCount - Days of the current week with an activity that counts.
 * @property isCurrentWeekMet - Whether the current week reached the target.
 * @property isAtRisk - Whether a streak is running and the current week has not reached the target.
 * @property minActiveDaysPerWeek - The owner's weekly target, in days.
 * @property recentWeeks - The latest weeks, oldest first, ending with the current one.
 */
export interface WeeklyStreak {
  currentStreakWeeks: number
  longestStreakWeeks: number
  longestStreakStartDate: string | null
  longestStreakEndDate: string | null
  currentWeekActiveDayCount: number
  isCurrentWeekMet: boolean
  isAtRisk: boolean
  minActiveDaysPerWeek: number
  recentWeeks: StreakWeek[]
}

/**
 * What a week needs to keep the user's streak.
 *
 * @property minActiveDaysPerWeek - Days a week that need an activity.
 * @property activityTypes - The activity types that count; empty when every type does.
 * @property version - The row version, sent back in `If-Match`.
 */
export interface StreakSettings {
  minActiveDaysPerWeek: number
  activityTypes: Schemas['ActivityType'][]
  version: number
}
