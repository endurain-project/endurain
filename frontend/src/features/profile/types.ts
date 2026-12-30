import type { Schemas } from '@/types'

/** Edit body for the user's own profile (all fields optional). */
export type ProfileUpdateDto = Schemas['ProfileUpdate']

/** Update body for the user's privacy settings. */
export type PrivacyUpdateDto = Schemas['UserPrivacySettingsUpdate']

/** Raw `/profile/limits` payload (snake_case wire shape). */
export type AccountLimitsDto = Schemas['AccountLimitsRead']

/** What an administrator limits on the user's account. */
export interface AccountLimits {
  /** How many days back the detail of activities is served, or `null` without a limit. */
  activityDetailDays: number | null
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
  /** Date format; `null` follows the language. */
  dateFormat: Schemas['DateFormat'] | null
  /** Time format; `null` follows the language. */
  timeFormat: Schemas['TimeFormat'] | null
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
