import type {
  PrivacySettings,
  ProfileDetails,
  ProfileDto,
  User,
  UserProfileDto,
} from '@/features/auth/types'

import { apiFetch } from '@/services/http'
import { rowVersion } from '@/services/ifMatch'
import { mapUserProfile, resolveAvatarUrl } from './mappers'

/**
 * Fetches and normalizes the authenticated user's profile.
 *
 * @param signal - Optional abort signal so callers (e.g. TanStack Query) can
 *   cancel the request when a component unmounts or a query is invalidated.
 * @returns The current authenticated user, mapped to the clean {@link User} model.
 * @throws {HttpError} When the access token is invalid or the profile cannot be loaded.
 */
export async function fetchCurrentUser(signal?: AbortSignal): Promise<User> {
  return mapUserProfile(await apiFetch<UserProfileDto>('/profile', { signal }))
}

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
    hidePhotos: dto.hide_activity_photos ?? false,
    hideCalories: dto.hide_activity_calories ?? false,
    discoverable: dto.discoverable ?? true,
    goalCompletionsShared: dto.goal_completions_shared ?? false,
    streakShared: dto.streak_shared ?? false,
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
    dateFormat: dto.date_format ?? null,
    timeFormat: dto.time_format ?? null,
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
