import type { Schemas } from '@/types'

/** Raw authenticated `/profile` payload (snake_case wire shape). */
export type ProfileDto = Schemas['UserMe']

/** Edit body for the user's own profile (all fields optional). */
export type ProfileUpdateDto = Schemas['ProfileUpdate']

/** Update body for the user's privacy settings. */
export type PrivacyUpdateDto = Schemas['UserPrivacySettingsUpdate']

/** Raw `/profile/limits` payload (snake_case wire shape). */
export type AccountLimitsDto = Schemas['AccountLimitsRead']

/** What an administrator limits on the user's account. */
export interface AccountLimits {
  /** How many days back health data is served, or `null` without a limit. */
  healthDetailDays: number | null
}

/** Where the user's profile import is, as the backend reports it. */
export type ProfileImportStatus = Schemas['ProfileImportStatus']

/** Why a profile import failed. */
export type ProfileImportFailure = NonNullable<ProfileImportStatus['error_code']>

/** Where the user's profile export is, as the backend reports it. */
export type ProfileExportStatus = Schemas['ProfileExportStatus']

/** Activity visibility level, mirrored from the backend enum. */
export type ActivityVisibility = Schemas['ActivityVisibility']

/**
 * Per-activity-field privacy preferences. Each `hide*` flag, when on, omits
 * that data from activities shared beyond the owner. Mapped from the backend's
 * nullable `hide_activity_*` columns (normalized to plain booleans).
 *
 * @property defaultActivityVisibility - Visibility applied to new activities.
 * @property hideStartTime - Hide the activity start time.
 * @property hideLocation - Hide the activity location.
 * @property hideMap - Hide the activity map/route.
 * @property hideHr - Hide heart-rate data.
 * @property hidePower - Hide power data.
 * @property hideCadence - Hide cadence data.
 * @property hideElevation - Hide elevation data.
 * @property hideSpeed - Hide speed data.
 * @property hidePace - Hide pace data.
 * @property hideLaps - Hide lap splits.
 * @property hideWorkoutSetsSteps - Hide workout sets and steps.
 * @property hideGear - Hide the gear used.
 * @property hideCalories - Hide calories, which can reveal body weight.
 * @property discoverable - Appear in other users' username search.
 */
export interface PrivacySettings {
  /** The row version, sent back in `If-Match` so an edit of a stale copy is refused. */
  version: number
  defaultActivityVisibility: ActivityVisibility
  hideStartTime: boolean
  hideLocation: boolean
  hideMap: boolean
  hideHr: boolean
  hidePower: boolean
  hideCadence: boolean
  hideElevation: boolean
  hideSpeed: boolean
  hidePace: boolean
  hideLaps: boolean
  hideWorkoutSetsSteps: boolean
  hideGear: boolean
  hideCalories: boolean
  discoverable: boolean
}

/**
 * The clean, camel-cased self-profile model used by the profile settings zone.
 * Carries the editable identity fields plus the read-only account context and
 * the nested {@link PrivacySettings}. Mapped from {@link ProfileDto} at the
 * service boundary so components never touch the raw DTO.
 *
 * @property id - Stable unique identifier.
 * @property name - Display name.
 * @property username - Login handle.
 * @property email - Account email.
 * @property pendingEmail - Address awaiting confirmation, or `null` when no change is pending.
 * @property pendingEmailExpiresAt - When the pending address's confirmation link expires, or `null`.
 * @property city - City, or `null`.
 * @property birthdate - Birthdate (ISO date), or `null`.
 * @property gender - Gender.
 * @property units - Measurement system.
 * @property weightUnits - Weight units override, or `null` to follow `units`.
 * @property currency - Preferred currency.
 * @property height - Height in centimetres, or `null`.
 * @property preferredLanguage - Backend language code.
 * @property firstDayOfWeek - First day of the week.
 * @property timezone - IANA timezone the athlete lives in, or `null` when unset.
 * @property accessType - Authorization tier (read-only here).
 * @property hasLocalPassword - Whether the account has a local password (false for SSO-only).
 * @property stravaLinked - Whether a Strava account is connected.
 * @property stravaRevokedAt - When Strava access ended because it was revoked on Strava, or `null`.
 * @property stravaDataDeletionAt - When Strava-synced activities and gear are deleted unless Strava is
 *   reconnected, or `null`.
 * @property garminLinked - Whether a Garmin Connect account is connected.
 * @property garminLinkMethod - How Garmin Connect is linked, or `null` while it is not.
 * @property photoPath - Backend-issued photo URL, or `null` when unset.
 * @property avatarUrl - Servable avatar URL derived from `photoPath`, or `null`.
 * @property privacy - The user's privacy preferences.
 */
export interface ProfileDetails {
  id: string
  /** The row version, sent back in `If-Match` so an edit of a stale copy is refused. */
  version: number
  name: string
  username: string
  email: string
  pendingEmail: string | null
  pendingEmailExpiresAt: string | null
  city: string | null
  birthdate: string | null
  gender: Schemas['Gender']
  units: Schemas['Units']
  weightUnits: Schemas['Units'] | null
  currency: Schemas['Currency']
  height: number | null
  preferredLanguage: Schemas['Language']
  firstDayOfWeek: Schemas['WeekDay']
  timezone: string | null
  accessType: Schemas['UserAccessType']
  hasLocalPassword: boolean
  mfaEnabled: boolean
  stravaLinked: boolean
  stravaRevokedAt: string | null
  stravaDataDeletionAt: string | null
  garminLinked: boolean
  garminLinkMethod: NonNullable<ProfileDto['garminconnect_link_method']> | null
  photoPath: string | null
  avatarUrl: string | null
  privacy: PrivacySettings
}

/**
 * The editable identity fields the user can change about their own profile.
 * Excludes the email (changed through the step-up protected security flow), the photo
 * (managed by the separate upload/delete actions) and the privacy settings (saved through
 * their own endpoint).
 */
export interface ProfileEditInput {
  name: string
  city: string | null
  birthdate: string | null
  gender: Schemas['Gender']
  units: Schemas['Units']
  /**
   * Weight units override, independent of `units`; `null` means the weight
   * display follows `units` (the pre-split behaviour).
   */
  weightUnits: Schemas['Units'] | null
  currency: Schemas['Currency']
  height: number | null
  preferredLanguage: Schemas['Language']
  firstDayOfWeek: Schemas['WeekDay']
  /**
   * IANA timezone the athlete lives in. Used server-side as the fallback for
   * activities imported without a GPS track, which would otherwise inherit the
   * server's timezone.
   */
  timezone: string | null
}

/** Raw default-gear payload (snake_case wire shape). */
export type DefaultGearDto = Schemas['UserDefaultGearRead']

/** Update body for the user's default gear (the assignments only). */
export type DefaultGearUpdateDto = Schemas['UserDefaultGearUpdate']

/**
 * The user's default gear: the gear a new activity of each activity type gets. Mapped from
 * {@link DefaultGearDto} at the service boundary.
 *
 * @property id - Stable record identifier.
 * @property userId - Owning user id.
 * @property version - The row version, sent back in `If-Match` so an edit of a stale copy is refused.
 * @property assignments - The default gear ids of each activity type that has some.
 */
export interface DefaultGear {
  id: string
  userId: string
  version: number
  assignments: Partial<Record<Schemas['ActivityType'], string[]>>
}

/**
 * The editable default gear: for each activity type, the gear picked for each gear type it takes, or `null` for
 * none. One selector edits each entry.
 */
export type DefaultGearValues = Partial<
  Record<Schemas['ActivityType'], Partial<Record<Schemas['GearType'], string | null>>>
>
