import type { Schemas } from '@/types'

export type WeeklyStreakDto = Schemas['UserStreakRead']
export type StreakSettingsDto = Schemas['UserStreakSettingsRead']
export type StreakSettingsUpdateDto = Schemas['UserStreakSettingsUpdate']

/** What a weekly target counts: days with an activity, or activities. */
export type StreakTargetUnit = Schemas['StreakTargetUnit']

/** The highest weekly target of each unit, as the backend accepts it. */
export const MAX_PER_WEEK: Record<StreakTargetUnit, number> = { days: 7, activities: 21 }

/**
 * One week of a streak's history.
 *
 * @property startDate - First day of the week, as an ISO date.
 * @property count - Days with an activity, or activities, of the week, as the target counts them.
 * @property isMet - Whether the week reached the weekly target.
 */
export interface StreakWeek {
  startDate: string
  count: number
  isMet: boolean
}

/**
 * One day of a streak's current week.
 *
 * @property date - The day, as an ISO date.
 * @property activityCount - Activities of the day that count towards the streak.
 * @property activityType - The type of the latest one, or `null` without any.
 */
export interface StreakDay {
  date: string
  activityCount: number
  activityType: Schemas['ActivityType'] | null
}

/**
 * A user's weekly streak.
 *
 * @property currentStreakWeeks - Weeks in a row that reached the target, up to now.
 * @property longestStreakWeeks - The longest run of weeks that reached the target.
 * @property longestStreakStartDate - First day of the longest streak's first week, or `null` without one.
 * @property longestStreakEndDate - First day of the longest streak's last week, or `null` without one.
 * @property today - The current date in the owner's timezone, as an ISO date.
 * @property currentWeekDays - The seven days of the current week, in order.
 * @property currentWeekCount - Days with an activity, or activities, of the current week, as the target counts them.
 * @property isCurrentWeekMet - Whether the current week reached the target.
 * @property isAtRisk - Whether a streak is running and needs every day the current week has left.
 * @property targetUnit - What the owner's weekly target counts.
 * @property minPerWeek - The owner's weekly target.
 * @property recentWeeks - The latest weeks, oldest first, ending with the current one.
 */
export interface WeeklyStreak {
  currentStreakWeeks: number
  longestStreakWeeks: number
  longestStreakStartDate: string | null
  longestStreakEndDate: string | null
  today: string
  currentWeekDays: StreakDay[]
  currentWeekCount: number
  isCurrentWeekMet: boolean
  isAtRisk: boolean
  targetUnit: StreakTargetUnit
  minPerWeek: number
  recentWeeks: StreakWeek[]
}

/**
 * What a week needs to keep the user's streak.
 *
 * @property enabled - Whether the user keeps a streak.
 * @property targetUnit - What the target counts.
 * @property minPerWeek - The days or activities a week needs.
 * @property activityTypes - The activity types that count; empty when every type does.
 * @property version - The row version, sent back in `If-Match`.
 */
export interface StreakSettings {
  enabled: boolean
  targetUnit: StreakTargetUnit
  minPerWeek: number
  activityTypes: Schemas['ActivityType'][]
  version: number
}
