import type {
  StreakSettings,
  StreakSettingsDto,
  StreakSettingsUpdateDto,
  WeeklyStreak,
  WeeklyStreakDto,
} from '@/features/streaks/types'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'

/**
 * Maps a raw streak payload to the clean {@link WeeklyStreak} model.
 *
 * @param dto - Raw streak payload from the backend.
 * @returns The normalized streak.
 */
export function mapWeeklyStreak(dto: WeeklyStreakDto): WeeklyStreak {
  return {
    currentStreakWeeks: dto.current_streak_weeks,
    longestStreakWeeks: dto.longest_streak_weeks,
    longestStreakStartDate: dto.longest_streak_start_date,
    longestStreakEndDate: dto.longest_streak_end_date,
    currentWeekActiveDayCount: dto.current_week_active_day_count,
    isCurrentWeekMet: dto.is_current_week_met,
    isAtRisk: dto.is_at_risk,
    minActiveDaysPerWeek: dto.min_active_days_per_week,
    recentWeeks: dto.recent_weeks.map((week) => ({
      startDate: week.start_date,
      activeDayCount: week.active_day_count,
      isMet: week.is_met,
    })),
  }
}

/**
 * Maps a raw settings payload to the clean {@link StreakSettings} model.
 *
 * @param dto - Raw settings payload from the backend.
 * @returns The normalized settings.
 */
export function mapStreakSettings(dto: StreakSettingsDto): StreakSettings {
  return {
    minActiveDaysPerWeek: dto.min_active_days_per_week,
    activityTypes: dto.activity_types,
    version: rowVersion(dto.version),
  }
}

/**
 * Fetches the authenticated user's weekly streak.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The streak, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchMyWeeklyStreak(signal?: AbortSignal): Promise<WeeklyStreak> {
  return mapWeeklyStreak(await apiFetch<WeeklyStreakDto>('/profile/streak', { signal }))
}

/**
 * Fetches what a week needs to keep the authenticated user's streak.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The settings, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchStreakSettings(signal?: AbortSignal): Promise<StreakSettings> {
  return mapStreakSettings(
    await apiFetch<StreakSettingsDto>('/profile/streak-settings', { signal }),
  )
}

/**
 * Replaces what a week needs to keep the authenticated user's streak.
 *
 * @param settings - The new settings, and the version they were read at.
 * @returns The stored settings, mapped to the clean model.
 * @throws {HttpError} When the request fails, including 412 when stale.
 */
export async function updateStreakSettings(settings: StreakSettings): Promise<StreakSettings> {
  const payload: StreakSettingsUpdateDto = {
    min_active_days_per_week: settings.minActiveDaysPerWeek,
    activity_types: settings.activityTypes,
  }
  const dto = await apiFetch<StreakSettingsDto>('/profile/streak-settings', {
    method: 'PUT',
    headers: ifMatchHeaders(settings.version),
    body: JSON.stringify(payload),
  })
  return mapStreakSettings(dto)
}
