import type {
  AccountLimits,
  AccountLimitsDto,
  PrivacySettings,
  PrivacyUpdateDto,
  ProfileDetails,
  ProfileDto,
  ProfileEditInput,
  ProfileUpdateDto,
} from '@/features/profile/types'

import { resolveAvatarUrl } from '@/features/auth/services/mappers'
import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'

/**
 * Maps the privacy subset of a `/profile` payload to {@link PrivacySettings},
 * normalizing the backend's nullable columns to plain booleans and a concrete
 * default visibility.
 *
 * @param dto - Raw `/profile` payload.
 * @returns The normalized privacy settings.
 */
export function mapPrivacySettings(dto: ProfileDto): PrivacySettings {
  return {
    version: rowVersion(dto.privacy_settings_version),
    defaultActivityVisibility:
      (dto.default_activity_visibility as PrivacySettings['defaultActivityVisibility'] | null) ??
      'private',
    hideStartTime: dto.hide_activity_start_time ?? false,
    hideLocation: dto.hide_activity_location ?? false,
    hideMap: dto.hide_activity_map ?? false,
    hideHr: dto.hide_activity_hr ?? false,
    hidePower: dto.hide_activity_power ?? false,
    hideCadence: dto.hide_activity_cadence ?? false,
    hideElevation: dto.hide_activity_elevation ?? false,
    hideSpeed: dto.hide_activity_speed ?? false,
    hidePace: dto.hide_activity_pace ?? false,
    hideLaps: dto.hide_activity_laps ?? false,
    hideWorkoutSetsSteps: dto.hide_activity_workout_sets_steps ?? false,
    hideGear: dto.hide_activity_gear ?? false,
    hideCalories: dto.hide_activity_calories ?? false,
    discoverable: dto.discoverable ?? true,
  }
}

/**
 * Maps a raw `/profile` (`UserMe`) payload to the clean {@link ProfileDetails}
 * model — the single boundary where the backend wire format is normalized.
 *
 * @param dto - Raw `/profile` payload from the backend.
 * @returns The normalized self-profile model.
 */
export function mapProfileDetails(dto: ProfileDto): ProfileDetails {
  return {
    id: dto.id,
    version: rowVersion(dto.version),
    name: dto.name,
    username: dto.username,
    email: dto.email,
    pendingEmail: dto.pending_email ?? null,
    pendingEmailExpiresAt: dto.pending_email_expires_at ?? null,
    city: dto.city ?? null,
    birthdate: dto.birthdate ?? null,
    gender: dto.gender,
    units: dto.units,
    weightUnits: dto.weight_units ?? null,
    currency: dto.currency,
    height: dto.height ?? null,
    preferredLanguage: dto.preferred_language,
    firstDayOfWeek: dto.first_day_of_week,
    timezone: dto.timezone ?? null,
    accessType: dto.access_type,
    hasLocalPassword: dto.has_local_password,
    mfaEnabled: dto.mfa_enabled,
    stravaLinked: dto.is_strava_linked ?? false,
    stravaRevokedAt: dto.strava_revoked_at ?? null,
    stravaDataDeletionAt: dto.strava_data_deletion_at ?? null,
    garminLinked: dto.is_garminconnect_linked ?? false,
    garminLinkMethod: dto.garminconnect_link_method ?? null,
    photoPath: dto.photo_path ?? null,
    avatarUrl: resolveAvatarUrl(dto.photo_path),
    privacy: mapPrivacySettings(dto),
  }
}

/**
 * Fetches the authenticated user's full profile (identity + privacy).
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The profile, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchProfile(signal?: AbortSignal): Promise<ProfileDetails> {
  const dto = await apiFetch<ProfileDto>('/profile', { signal })
  return mapProfileDetails(dto)
}

/**
 * Fetches the limits that apply to the authenticated user's account.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The limits the app shows something about.
 * @throws {HttpError} When the request fails.
 */
export async function fetchAccountLimits(signal?: AbortSignal): Promise<AccountLimits> {
  const dto = await apiFetch<AccountLimitsDto>('/profile/limits', { signal })
  return { healthDetailDays: dto.health_detail_days }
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
    hide_activity_calories: privacy.hideCalories,
    discoverable: privacy.discoverable,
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
