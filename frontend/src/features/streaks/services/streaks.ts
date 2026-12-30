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
    today: dto.today,
    currentWeekDays: dto.current_week_days.map((day) => ({
      date: day.local_date,
      activityCount: day.activity_count,
      activityType: day.activity_type,
    })),
    currentWeekCount: dto.current_week_count,
    isCurrentWeekMet: dto.is_current_week_met,
    isAtRisk: dto.is_at_risk,
    targetUnit: dto.target_unit,
    minPerWeek: dto.min_per_week,
    recentWeeks: dto.recent_weeks.map((week) => ({
      startDate: week.start_date,
      count: week.count,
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
    enabled: dto.enabled,
    targetUnit: dto.target_unit,
    minPerWeek: dto.min_per_week,
    activityTypes: dto.activity_types,
    version: rowVersion(dto.version),
  }
}

/**
 * Fetches the authenticated user's weekly streak.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The streak, mapped to the clean model, or `null` while the user keeps none.
 * @throws {HttpError} When the request fails.
 */
export async function fetchMyWeeklyStreak(signal?: AbortSignal): Promise<WeeklyStreak | null> {
  const dto = await apiFetch<WeeklyStreakDto | null>('/profile/streak', { signal })
  return dto ? mapWeeklyStreak(dto) : null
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
    enabled: settings.enabled,
    target_unit: settings.targetUnit,
    min_per_week: settings.minPerWeek,
    activity_types: settings.activityTypes,
  }
  const dto = await apiFetch<StreakSettingsDto>('/profile/streak-settings', {
    method: 'PUT',
    headers: ifMatchHeaders(settings.version),
    body: JSON.stringify(payload),
  })
  return mapStreakSettings(dto)
}
