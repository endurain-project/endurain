import type { PrivacySettings } from '@/features/auth/types'
import type {
  AccountLimits,
  AccountLimitsDto,
  PrivacyUpdateDto,
  ProfileEditInput,
  ProfileUpdateDto,
} from '@/features/profile/types'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders } from '@/services/ifMatch'

/**
 * Fetches the limits that apply to the authenticated user's account.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The limits the app shows something about.
 * @throws {HttpError} When the request fails.
 */
export async function fetchAccountLimits(signal?: AbortSignal): Promise<AccountLimits> {
  const dto = await apiFetch<AccountLimitsDto>('/profile/limits', { signal })
  return {
    activityDetailDays: dto.activity_detail_days,
    healthDetailDays: dto.health_detail_days,
  }
}

/**
 * Updates the authenticated user's editable identity fields.
 *
 * @param input - The clean profile edit input.
 * @param version - The profile version the form was loaded at, for `If-Match`.
 * @throws {HttpError} When the request fails, including 412 when stale.
 */
export async function updateProfile(
  input: Partial<ProfileEditInput>,
  version: number,
): Promise<void> {
  const payload: ProfileUpdateDto = {
    name: input.name,
    city: input.city,
    birthdate: input.birthdate,
    gender: input.gender,
    units: input.units,
    weight_units: input.weightUnits,
    currency: input.currency,
    height: input.height,
    preferred_language: input.preferredLanguage,
    first_day_of_week: input.firstDayOfWeek,
    date_format: input.dateFormat,
    time_format: input.timeFormat,
    timezone: input.timezone,
  }
  await apiFetch('/profile', {
    method: 'PATCH',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
}

/**
 * Updates the authenticated user's privacy settings.
 *
 * @param privacy - The clean privacy settings, carrying the version they were loaded at.
 * @throws {HttpError} When the request fails, including 412 when stale.
 */
export async function updatePrivacySettings(privacy: PrivacySettings): Promise<void> {
  const payload: PrivacyUpdateDto = {
    default_activity_visibility: privacy.defaultActivityVisibility,
    hide_activity_start_time: privacy.hideStartTime,
    hide_activity_location: privacy.hideLocation,
    hide_activity_map: privacy.hideMap,
    hide_activity_hr: privacy.hideHr,
    hide_activity_power: privacy.hidePower,
    hide_activity_cadence: privacy.hideCadence,
    hide_activity_elevation: privacy.hideElevation,
    hide_activity_speed: privacy.hideSpeed,
    hide_activity_pace: privacy.hidePace,
    hide_activity_laps: privacy.hideLaps,
    hide_activity_workout_sets_steps: privacy.hideWorkoutSetsSteps,
    hide_activity_gear: privacy.hideGear,
    hide_activity_photos: privacy.hidePhotos,
    hide_activity_calories: privacy.hideCalories,
    discoverable: privacy.discoverable,
    goal_completions_shared: privacy.goalCompletionsShared,
    streak_shared: privacy.streakShared,
  }
  await apiFetch('/profile/privacy', {
    method: 'PATCH',
    headers: ifMatchHeaders(privacy.version),
    body: JSON.stringify(payload),
  })
}

/**
 * Uploads a new profile photo. The image is sent as multipart form data under
 * the `file` field; the backend validates it and stores it under a
 * server-generated name, so the caller's filename never builds a path.
 *
 * @param file - The image to upload.
 * @throws {HttpError} When the upload fails (e.g. wrong file type).
 */
export async function uploadProfilePhoto(file: File): Promise<void> {
  const formData = new FormData()
  formData.append('file', file, file.name)
  await apiFetch('/profile/photo', { method: 'PUT', body: formData, timeoutMs: 0 })
}

/**
 * Removes the authenticated user's profile photo.
 *
 * @throws {HttpError} When the request fails.
 */
export async function deleteProfilePhoto(): Promise<void> {
  await apiFetch('/profile/photo', { method: 'DELETE', responseType: 'void' })
}
