import type { Schemas } from '@/types'

/**
 * The authenticated user as consumed by the app: a clean, camel-cased, fully
 * typed model decoupled from the backend wire format, so API changes are
 * absorbed by the mapper instead of scattered across components.
 *
 * @property id - Stable unique identifier.
 * @property name - Display name shown in the navbar.
 * @property username - Login handle.
 * @property email - Account email.
 * @property preferredLanguage - Backend language code used to pick a locale.
 * @property accessType - Authorization tier.
 * @property active - Whether the account is active.
 * @property mfaEnabled - Whether MFA is enabled.
 * @property avatarUrl - Absolute avatar URL, or `null` when unset.
 * @property isStravaLinked - Whether a Strava integration is linked.
 * @property isGarminConnectLinked - Whether a Garmin Connect integration is linked.
 * @property hasLocalPassword - Whether the account has a local password.
 * @property units - Measurement system used to present distances and heights.
 * @property weightUnits - Measurement system used to present body weight; falls
 *   back to `units` when the user has not set an explicit override.
 * @property currency - Preferred currency for monetary values.
 * @property firstDayOfWeek - First day used for calendar week boundaries.
 * @property dateFormat - Date format, or `null` to follow the language.
 * @property timeFormat - Time format, or `null` to follow the language.
 */
export interface User {
  id: string
  name: string
  username: string
  email: string
  preferredLanguage: string
  accessType: string
  active: boolean
  mfaEnabled: boolean
  avatarUrl: string | null
  isStravaLinked: boolean
  isGarminConnectLinked: boolean
  hasLocalPassword: boolean
  units: Schemas['Units']
  weightUnits: Schemas['Units']
  currency: Schemas['Currency']
  firstDayOfWeek: Schemas['WeekDay']
  dateFormat: Schemas['DateFormat'] | null
  timeFormat: Schemas['TimeFormat'] | null
}

/**
 * Raw `/profile` response as returned by the backend. Narrowed from the
 * generated `UserMe` schema to the fields the app maps, so the snake-case
 * keys and number-encoded booleans track the backend contract exactly. Never
 * consume this shape in components — map it to {@link User} at the service
 * boundary.
 */
export type UserProfileDto = Pick<
  Schemas['UserMe'],
  | 'id'
  | 'name'
  | 'username'
  | 'email'
  | 'preferred_language'
  | 'access_type'
  | 'active'
  | 'mfa_enabled'
  | 'photo_path'
  | 'is_strava_linked'
  | 'is_garminconnect_linked'
  | 'has_local_password'
  | 'units'
  | 'weight_units'
  | 'currency'
  | 'first_day_of_week'
  | 'date_format'
  | 'time_format'
>

/** Raw authenticated `/profile` payload (snake_case wire shape). */
export type ProfileDto = Schemas['UserMe']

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
 * @property hidePhotos - Hide the photos.
 * @property hideCalories - Hide calories, which can reveal body weight.
 * @property discoverable - Appear in other users' username search.
 * @property goalCompletionsShared - Show others which activities completed a goal.
 * @property streakShared - Show others the weekly streak on the profile.
 */
export interface PrivacySettings {
  /** The row version, sent back in `If-Match` so an edit of a stale copy is refused. */
  version: number
  defaultActivityVisibility: Schemas['ActivityVisibility']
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
  hidePhotos: boolean
  hideCalories: boolean
  discoverable: boolean
  goalCompletionsShared: boolean
  streakShared: boolean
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
 * @property dateFormat - Date format, or `null` to follow the language.
 * @property timeFormat - Time format, or `null` to follow the language.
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
  dateFormat: Schemas['DateFormat'] | null
  timeFormat: Schemas['TimeFormat'] | null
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
 * Answer of `POST /auth/login`, told apart by its `next_step`: `mfa` and `password_change` ask for one more step,
 * `tokens` and `exchange` end the sign-in. Derived from the generated schemas.
 */
export type LoginResponse =
  | Schemas['MFARequiredRead']
  | Schemas['PasswordChangeRequiredRead']
  | Schemas['MobileSessionRead']
  | Schemas['TokenWebRead']

/** Answer of `POST /auth/mfa/verify`: any login answer except another MFA step. */
export type MfaVerifyResponse = Exclude<LoginResponse, Schemas['MFARequiredRead']>

/** Answer of `POST /auth/password-change`: the web tokens, or the session of a mobile client. */
export type PasswordChangeResponse = Exclude<
  MfaVerifyResponse,
  Schemas['PasswordChangeRequiredRead']
>

/**
 * MFA verification request payload. Derived from the backend's generated
 * `MFALoginRequest` schema.
 */
export type MfaLoginRequest = Schemas['MFALoginRequest']

/**
 * Password-change step payload. Derived from the backend's generated
 * `PasswordChangeLoginRequest` schema.
 */
export type PasswordChangeLoginRequest = Schemas['PasswordChangeLoginRequest']

/**
 * Sign-up request payload sent to `POST /public/sign-up/request`. Derived from the
 * backend's generated `UserSignup` schema so a contract change surfaces as a
 * TypeScript error here instead of a silent runtime mismatch.
 */
export type SignUpRequest = Schemas['UserSignup']

/**
 * Sign-up response returned by the sign-up routes, naming what the client does next
 * (`next_step`: sign in, check the email, or await an administrator's approval).
 */
export type SignUpResponse = Schemas['SignUpRead']

/** Body of `POST /public/sign-up/confirm`: the emailed token and the chosen password. */
export type SignUpConfirm = Schemas['SignUpConfirm']

/** Body of `POST /public/email-change/confirm`: the token of the link emailed to the new address. */
export type EmailChangeConfirm = Schemas['EmailChangeConfirm']

/** Request body that reports an emailed email-change notice as not made by the account's owner. */
export type EmailChangeCancel = Schemas['EmailChangeCancel']

/** What `POST /public/email-change/cancel` did: whether the change had been confirmed and the address restored. */
export type EmailChangeCancelResult = Schemas['EmailChangeCancelRead']

/** Body of `POST /public/sign-up/resend`. */
export type SignUpResend = Schemas['SignUpResend']

/**
 * Whether the installation still needs its first administrator.
 *
 * @property onboardingRequired - `true` only while no account exists.
 */
export interface OnboardingStatus {
  onboardingRequired: boolean
}

/** Body of `POST /public/onboarding`, derived from the generated `OnboardingCreate` schema. */
export type OnboardingRequest = Schemas['OnboardingCreate']

/** Sign-out answer: the identity provider's end-session URL, or `null` when there is none. */
export type LogoutResponse = Schemas['LogoutRead']
