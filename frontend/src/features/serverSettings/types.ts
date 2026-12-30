import type { Schemas } from '@/types'

/** Raw authenticated server-settings payload (snake_case wire shape). */
export type ServerSettingsDto = Schemas['ServerSettingsAdminRead']

/**
 * Editable server-settings body for the `PUT`. The backend forbids extra
 * fields and replaces the whole record, so every column must round-trip — the
 * derived type makes a missing field a compile error in {@link toServerSettingsWire}.
 */
export type ServerSettingsEditDto = Schemas['ServerSettingsEditRequest']

/** One record of the server log. */
export type LogEntry = Schemas['LogEntry']

/** A slice of the server log with the cursor for reading what follows it. */
export type LogPage = Schemas['CursorPage_LogEntry_']

/** Log severity, mirrored from the backend enum (`DEBUG` to `CRITICAL`). */
export type LogLevel = Schemas['LogLevel']

/**
 * What the log viewer filters on.
 *
 * @property level - Lowest severity to show, or null for all.
 * @property search - Text a record must contain; empty for no text filter.
 */
export interface LogFilters {
  level: LogLevel | null
  search: string
}

/** Raw tile-map template payload (snake_case wire shape). */
export type TileMapsTemplateDto = Schemas['TileMapsTemplate']

/** Measurement system, mirrored from the backend enum (`metric` | `imperial`). */
export type Units = Schemas['Units']

/** Currency, mirrored from the backend enum (`euro` | `dollar` | `pound`). */
export type Currency = Schemas['Currency']

/** Which accounts the server requires to have MFA, mirrored from the backend enum. */
export type RequireMfa = Schemas['RequireMfa']
export type ActivityFileRetention = Schemas['ActivityFileRetention']

/** Who may see an activity, mirrored from the backend enum. */
export type ActivityVisibility = Schemas['ActivityVisibility']

/** Reverse-geocoding service, mirrored from the backend enum (`nominatim` | `photon` | `geocode`). */
export type GeocodingService = Schemas['GeocodingService']

/**
 * The clean, camel-cased server-settings model used across the admin zone.
 * Carries every editable column — not just the ones a section renders —
 * because the backend's edit endpoint replaces the whole record, so unedited
 * fields must round-trip untouched (see {@link toServerSettingsWire}). Mapped
 * from {@link ServerSettingsDto} at the service boundary so components never
 * touch the raw DTO.
 *
 * @property id - Stable singleton identifier (always 1; round-tripped).
 * @property version - Row version behind the `ETag`, echoed as `If-Match` on save so a stale form is refused.
 * @property units - Default measurement system for new users.
 * @property currency - Default currency for new users.
 * @property numRecordsPerPage - Server-enforced page size for paginated lists.
 * @property publicShareableLinks - Whether public shareable activity links are enabled.
 * @property publicShareableLinksUserInfo - Whether public links reveal the owner's info.
 * @property loginPhotoSet - Whether a custom login photo is configured (managed via upload/delete).
 * @property signupEnabled - Whether self-service sign-up is allowed.
 * @property signupSsoEnabled - Whether identity providers may create accounts at first sign-in.
 * @property signupRequireAdminApproval - Whether new sign-ups await admin approval.
 * @property signupRequireEmailVerification - Whether new sign-ups must verify email.
 * @property ssoEnabled - Whether SSO/IdP login is enabled.
 * @property localLoginEnabled - Whether username/password login is allowed.
 * @property ssoAutoRedirect - Whether to auto-redirect when a single IdP is configured.
 * @property tileserverUrl - Map tile URL template (`{z}`/`{x}`/`{y}` placeholders).
 * @property tileserverAttribution - Attribution string shown on the map.
 * @property tileserverApiKeySet - Whether a tile-server API key is stored (the key itself is never returned).
 * @property tileserverRegenerateThumbnailsOnChange - Whether to regenerate thumbnails when map settings change.
 * @property mapBackgroundColor - Map background colour (`#RRGGBB`).
 * @property passwordLengthRegularUsers - Minimum password length for regular users.
 * @property passwordLengthAdminUsers - Minimum password length for admin users.
 * @property passwordBreachCheckEnabled - Whether a new password found in a known data breach is refused.
 * @property requireMfa - Which accounts must have MFA: none, the administrators or everyone.
 * @property geocodingService - Reverse-geocoding service.
 * @property geocodingHost - Host (and optional port) of the geocoding service, or null for its default host.
 * @property geocodingPath - Path of the geocoding API before `/reverse`, or null for none.
 * @property geocodingUseHttps - Whether the geocoding host is addressed over HTTPS.
 * @property geocodingRateLimit - Maximum geocoding requests per second (0 disables throttling).
 * @property sessionIdleTimeoutEnabled - Whether the session idle timeout is enforced (the absolute timeout always applies).
 * @property sessionIdleTimeoutHours - Hours of inactivity that end a session.
 * @property sessionAbsoluteTimeoutHours - Hours after which a session ends whatever its activity.
 * @property accessTokenExpireMinutes - Access token lifetime in minutes.
 * @property refreshTokenExpireDays - Refresh token lifetime in days.
 * @property apiKeyMaxLifetimeDays - Longest lifetime of a new API key, and its default, in days.
 * @property readNotificationRetentionDays - Days after which read notifications are purged (0 keeps them forever).
 * @property activityFileRetention - How long original activity files are kept: forever, for a number of days or not at all.
 * @property activityFileRetentionDays - Days after which an original activity file is removed (applies to `days`).
 * @property bulkImportFolderScanEnabled - Whether new files in the users' import folders are imported every hour.
 * @property activityPhotosWebpEnabled - Whether activity photos are stored as WebP; never switched off again.
 * @property defaultActivityVisibility - Default activity visibility a new account starts with.
 * @property defaultHideActivityStartTime - Whether a new account starts with the start time hidden from others.
 * @property defaultHideActivityLocation - Whether a new account starts with the location hidden from others.
 * @property defaultHideActivityMap - Whether a new account starts with the map hidden from others.
 * @property defaultHideActivityHr - Whether a new account starts with heart-rate data hidden from others.
 * @property defaultHideActivityPower - Whether a new account starts with power data hidden from others.
 * @property defaultHideActivityCadence - Whether a new account starts with cadence data hidden from others.
 * @property defaultHideActivityElevation - Whether a new account starts with elevation data hidden from others.
 * @property defaultHideActivitySpeed - Whether a new account starts with speed data hidden from others.
 * @property defaultHideActivityPace - Whether a new account starts with pace data hidden from others.
 * @property defaultHideActivityLaps - Whether a new account starts with laps hidden from others.
 * @property defaultHideActivityWorkoutSetsSteps - Whether a new account starts with workout sets, steps and climbs hidden from others.
 * @property defaultHideActivityGear - Whether a new account starts with the gear used hidden from others.
 * @property defaultHideActivityPhotos - Whether a new account starts with its photos hidden from others.
 * @property defaultHideActivityCalories - Whether a new account starts with calories hidden from others.
 * @property defaultDiscoverable - Whether a new account starts findable in other users' username search.
 * @property defaultGoalCompletionsShared - Whether a new account starts showing others which activities completed a goal.
 * @property defaultStreakShared - Whether a new account starts showing others its weekly streak.
 * @property geocodingApiKeyHeader - Header a Nominatim or Photon service reads the API key from, or null.
 * @property geocodingApiKeySet - Whether a geocoding API key is stored (the key itself is never returned).
 * @property stepUpFields - Keys (camelCase) of the settings whose change needs the administrator's step-up.
 * @property logsViewerEnabled - Whether the server log can be read through the API on this deployment (read-only).
 * @property adminConsoleUrl - The admin console the settings menu links to, when there is one (read-only).
 */
export interface ServerSettings {
  id: number
  version: number
  units: Units
  currency: Currency
  numRecordsPerPage: number
  publicShareableLinks: boolean
  publicShareableLinksUserInfo: boolean
  loginPhotoSet: boolean
  signupEnabled: boolean
  signupSsoEnabled: boolean
  signupRequireAdminApproval: boolean
  signupRequireEmailVerification: boolean
  ssoEnabled: boolean
  localLoginEnabled: boolean
  ssoAutoRedirect: boolean
  tileserverUrl: string
  tileserverAttribution: string
  tileserverApiKeySet: boolean
  tileserverRegenerateThumbnailsOnChange: boolean
  mapBackgroundColor: string
  passwordLengthRegularUsers: number
  passwordLengthAdminUsers: number
  passwordBreachCheckEnabled: boolean
  requireMfa: RequireMfa
  geocodingService: GeocodingService
  geocodingHost: string | null
  geocodingPath: string | null
  geocodingUseHttps: boolean
  geocodingRateLimit: number
  geocodingApiKeyHeader: string | null
  sessionIdleTimeoutEnabled: boolean
  sessionIdleTimeoutHours: number
  sessionAbsoluteTimeoutHours: number
  accessTokenExpireMinutes: number
  refreshTokenExpireDays: number
  apiKeyMaxLifetimeDays: number
  readNotificationRetentionDays: number
  activityFileRetention: ActivityFileRetention
  activityFileRetentionDays: number
  bulkImportFolderScanEnabled: boolean
  activityPhotosWebpEnabled: boolean
  defaultActivityVisibility: ActivityVisibility
  defaultHideActivityStartTime: boolean
  defaultHideActivityLocation: boolean
  defaultHideActivityMap: boolean
  defaultHideActivityHr: boolean
  defaultHideActivityPower: boolean
  defaultHideActivityCadence: boolean
  defaultHideActivityElevation: boolean
  defaultHideActivitySpeed: boolean
  defaultHideActivityPace: boolean
  defaultHideActivityLaps: boolean
  defaultHideActivityWorkoutSetsSteps: boolean
  defaultHideActivityGear: boolean
  defaultHideActivityPhotos: boolean
  defaultHideActivityCalories: boolean
  defaultDiscoverable: boolean
  defaultGoalCompletionsShared: boolean
  defaultStreakShared: boolean
  geocodingApiKeySet: boolean
  stepUpFields: (keyof ServerSettings)[]
  logsViewerEnabled: boolean
  adminConsoleUrl: string | null
}

/**
 * A selectable tile-server preset offered in the maps section. Selecting one
 * fills the URL/attribution/background-colour fields; `requiresApiKey*` drive
 * the inline guidance about where an API key must be configured.
 *
 * @property templateId - Stable preset identifier (or the sentinel `custom`).
 * @property name - Human-readable preset name.
 * @property urlTemplate - Tile URL template the preset applies.
 * @property attribution - Attribution string the preset applies.
 * @property mapBackgroundColor - Background colour the preset applies.
 * @property requiresApiKeyFrontend - Whether the preset needs a frontend API key.
 * @property requiresApiKeyBackend - Whether the preset needs a backend API key.
 */
export interface TileMapsTemplate {
  templateId: string
  name: string
  urlTemplate: string
  attribution: string
  mapBackgroundColor: string
  requiresApiKeyFrontend: boolean
  requiresApiKeyBackend: boolean
}

/**
 * The form-editable subset of {@link ServerSettings}. Excludes `id` (constant),
 * `version` and `loginPhotoSet` (managed by the separate upload/delete actions), both of
 * which round-trip from the freshest server state at save time. The API keys
 * are write-only: `tileserverApiKey` / `geocodingApiKey` hold a newly typed key
 * (empty keeps the stored one) and `removeTileserverApiKey` /
 * `removeGeocodingApiKey` ask for the stored key to be removed. The geocoding host,
 * path, key header, rate limit and the session policy and retention numbers are strings because the text inputs bind
 * strings; they are converted on save.
 */
export type ServerSettingsFormValues = Omit<
  ServerSettings,
  | 'id'
  | 'version'
  | 'loginPhotoSet'
  | 'tileserverApiKeySet'
  | 'geocodingApiKeySet'
  | 'stepUpFields'
  | 'logsViewerEnabled'
  | 'adminConsoleUrl'
  | 'geocodingHost'
  | 'geocodingPath'
  | 'geocodingApiKeyHeader'
  | 'geocodingRateLimit'
  | 'sessionIdleTimeoutHours'
  | 'sessionAbsoluteTimeoutHours'
  | 'accessTokenExpireMinutes'
  | 'refreshTokenExpireDays'
  | 'apiKeyMaxLifetimeDays'
  | 'readNotificationRetentionDays'
  | 'activityFileRetentionDays'
> & {
  tileserverApiKey: string
  removeTileserverApiKey: boolean
  geocodingHost: string
  geocodingPath: string
  geocodingApiKeyHeader: string
  geocodingRateLimit: string
  geocodingApiKey: string
  removeGeocodingApiKey: boolean
  sessionIdleTimeoutHours: string
  sessionAbsoluteTimeoutHours: string
  accessTokenExpireMinutes: string
  refreshTokenExpireDays: string
  apiKeyMaxLifetimeDays: string
  readNotificationRetentionDays: string
  activityFileRetentionDays: string
}

/**
 * Server settings to persist. The API keys are write-only: `undefined` keeps the
 * stored key, `null` removes it, a string replaces it.
 */
export type ServerSettingsUpdate = Omit<
  ServerSettings,
  | 'tileserverApiKeySet'
  | 'geocodingApiKeySet'
  | 'stepUpFields'
  | 'logsViewerEnabled'
  | 'adminConsoleUrl'
> & {
  tileserverApiKey?: string | null
  geocodingApiKey?: string | null
}

/** The login photo after an upload: the version that identifies the stored image. */
export type LoginPhotoDto = Schemas['LoginPhotoRead']

/** Raw email-status payload (the mail settings are valid, or why they are not). */
export type EmailStatusDto = Schemas['EmailStatus']

/** Raw authenticated mail-settings payload (snake_case wire shape). */
export type MailSettingsDto = Schemas['MailSettingsAdminRead']

/** Editable mail-settings body for the `PUT`: the whole record plus the administrator's step-up. */
export type MailSettingsEditDto = Schemas['MailSettingsEditRequest']

/** Mail connection security, mirrored from the backend enum (`starttls` | `ssl` | `none`). */
export type MailSecurity = Schemas['MailSecurity']

/**
 * The clean, camel-cased mail-server settings. Mapped from {@link MailSettingsDto}
 * at the service boundary so components never touch the raw DTO.
 *
 * @property version - Row version behind the `ETag`, echoed as `If-Match` on save so a stale form is refused.
 * @property host - Mail server hostname, or null when mail is disabled.
 * @property port - Mail server port.
 * @property security - How the connection is secured.
 * @property username - Authentication username, or null.
 * @property fromAddress - Sender address, or null when the username is used.
 * @property passwordSet - Whether a password is stored (the password itself is never returned).
 * @property emailStatus - Whether outgoing email is usable with these settings, and why not when it is not (read-only).
 */
export interface MailSettings {
  version: number
  host: string | null
  port: number
  security: MailSecurity
  username: string | null
  fromAddress: string | null
  passwordSet: boolean
  emailStatus: EmailStatusDto
}

/**
 * The form-editable subset of {@link MailSettings}. The password is write-only:
 * `password` holds a newly typed one (empty keeps the stored one) and
 * `removePassword` asks for the stored one to be removed. The port is a string
 * because the text input binds strings; it is validated and converted on save.
 */
export interface MailSettingsFormValues {
  host: string
  port: string
  security: MailSecurity
  username: string
  fromAddress: string
  password: string
  removePassword: boolean
}

/**
 * Mail settings to persist. `password` is write-only: `undefined` keeps the
 * stored password, `null` removes it, a string replaces it.
 */
export type MailSettingsUpdate = Omit<MailSettings, 'passwordSet' | 'emailStatus'> & {
  password?: string | null
}
