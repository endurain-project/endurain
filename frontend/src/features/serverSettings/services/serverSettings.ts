import type { StepUpInput, StepUpRequestDto } from '@/features/security/types'
import type {
  LogFilters,
  LoginPhotoDto,
  LogPage,
  MailSettings,
  MailSettingsDto,
  MailSettingsEditDto,
  MailSettingsUpdate,
  ServerSettings,
  ServerSettingsDto,
  ServerSettingsEditDto,
  ServerSettingsUpdate,
  TileMapsTemplate,
  TileMapsTemplateDto,
} from '@/features/serverSettings/types'

import { apiFetch } from '@/services/http'
import { snakeToCamel } from '@/services/fieldErrors'
import { ifMatchHeaders } from '@/services/ifMatch'
import { toStepUpWire } from '@/features/security/services/security'

/**
 * Maps a raw `ServerSettingsAdminRead` payload to the clean {@link ServerSettings}
 * model — the single boundary where the backend wire format (snake_case) is
 * normalized so components never see the raw DTO.
 *
 * @param dto - Raw server-settings payload from the backend.
 * @returns The normalized server-settings model; `stepUpFields` keeps only the names the settings have.
 */
export function mapServerSettings(dto: ServerSettingsDto): ServerSettings {
  const settings: Omit<ServerSettings, 'stepUpFields'> = {
    id: dto.id,
    version: dto.version,
    units: dto.units,
    currency: dto.currency,
    numRecordsPerPage: dto.num_records_per_page,
    publicShareableLinks: dto.public_shareable_links,
    publicShareableLinksUserInfo: dto.public_shareable_links_user_info,
    loginPhotoSet: dto.login_photo_set,
    signupEnabled: dto.signup_enabled,
    signupSsoEnabled: dto.signup_sso_enabled,
    signupRequireAdminApproval: dto.signup_require_admin_approval,
    signupRequireEmailVerification: dto.signup_require_email_verification,
    ssoEnabled: dto.sso_enabled,
    localLoginEnabled: dto.local_login_enabled,
    ssoAutoRedirect: dto.sso_auto_redirect,
    tileserverUrl: dto.tileserver_url,
    tileserverAttribution: dto.tileserver_attribution,
    tileserverApiKeySet: dto.tileserver_api_key_set,
    tileserverRegenerateThumbnailsOnChange: dto.tileserver_regenerate_thumbnails_on_change,
    mapBackgroundColor: dto.map_background_color,
    passwordLengthRegularUsers: dto.password_length_regular_users,
    passwordLengthAdminUsers: dto.password_length_admin_users,
    passwordBreachCheckEnabled: dto.password_breach_check_enabled,
    requireMfa: dto.require_mfa,
    geocodingService: dto.geocoding_service,
    geocodingHost: dto.geocoding_host,
    geocodingPath: dto.geocoding_path,
    geocodingUseHttps: dto.geocoding_use_https,
    geocodingRateLimit: dto.geocoding_rate_limit,
    geocodingApiKeyHeader: dto.geocoding_api_key_header,
    sessionIdleTimeoutEnabled: dto.session_idle_timeout_enabled,
    sessionIdleTimeoutHours: dto.session_idle_timeout_hours,
    sessionAbsoluteTimeoutHours: dto.session_absolute_timeout_hours,
    accessTokenExpireMinutes: dto.access_token_expire_minutes,
    refreshTokenExpireDays: dto.refresh_token_expire_days,
    apiKeyMaxLifetimeDays: dto.api_key_max_lifetime_days,
    readNotificationRetentionDays: dto.read_notification_retention_days,
    bulkImportFolderScanEnabled: dto.bulk_import_folder_scan_enabled,
    activityPhotosWebpEnabled: dto.activity_photos_webp_enabled,
    defaultActivityVisibility: dto.default_activity_visibility,
    defaultHideActivityStartTime: dto.default_hide_activity_start_time,
    defaultHideActivityLocation: dto.default_hide_activity_location,
    defaultHideActivityMap: dto.default_hide_activity_map,
    defaultHideActivityHr: dto.default_hide_activity_hr,
    defaultHideActivityPower: dto.default_hide_activity_power,
    defaultHideActivityCadence: dto.default_hide_activity_cadence,
    defaultHideActivityElevation: dto.default_hide_activity_elevation,
    defaultHideActivitySpeed: dto.default_hide_activity_speed,
    defaultHideActivityPace: dto.default_hide_activity_pace,
    defaultHideActivityLaps: dto.default_hide_activity_laps,
    defaultHideActivityWorkoutSetsSteps: dto.default_hide_activity_workout_sets_steps,
    defaultHideActivityGear: dto.default_hide_activity_gear,
    defaultHideActivityPhotos: dto.default_hide_activity_photos,
    defaultHideActivityCalories: dto.default_hide_activity_calories,
    defaultDiscoverable: dto.default_discoverable,
    defaultGoalCompletionsShared: dto.default_goal_completions_shared,
    defaultStreakShared: dto.default_streak_shared,
    activityFileRetention: dto.activity_file_retention,
    activityFileRetentionDays: dto.activity_file_retention_days,
    geocodingApiKeySet: dto.geocoding_api_key_set,
    logsViewerEnabled: dto.logs_viewer_enabled,
    adminConsoleUrl: dto.admin_console_url,
  }
  // A name the settings do not have cannot change from the form, so it is dropped.
  const stepUpFields = dto.step_up_fields
    .map(snakeToCamel)
    .filter((field): field is keyof ServerSettings => field in settings)
  return { ...settings, stepUpFields }
}

/**
 * Maps a raw `TileMapsTemplate` payload to the clean {@link TileMapsTemplate}.
 *
 * @param dto - Raw tile-map template payload from the backend.
 * @returns The normalized template model.
 */
export function mapTileMapsTemplate(dto: TileMapsTemplateDto): TileMapsTemplate {
  return {
    templateId: dto.template_id,
    name: dto.name,
    urlTemplate: dto.url_template,
    attribution: dto.attribution,
    mapBackgroundColor: dto.map_background_color,
    requiresApiKeyFrontend: dto.requires_api_key_frontend,
    requiresApiKeyBackend: dto.requires_api_key_backend,
  }
}

/**
 * Rebuilds the full editable wire payload from a {@link ServerSettings}. Every
 * editable column is sent because the edit endpoint forbids extra fields and
 * replaces the whole record, so unedited fields must round-trip untouched. The
 * row id and the login-photo flag are read-only: the photo routes own the flag. Deriving the
 * return type from the generated schema turns a missing field into a compile
 * error instead of a runtime `422`.
 *
 * @param settings - The server settings (already merged with any edits).
 * @param stepUp - The administrator's step-up credentials, or `null` when no security-relevant setting changes.
 * @returns The snake-cased editable body; it carries an API key only when one is being set or removed.
 */
export function toServerSettingsWire(
  settings: ServerSettingsUpdate,
  stepUp: StepUpInput | null,
): ServerSettingsEditDto {
  return {
    step_up: stepUp ? toStepUpWire(stepUp) : null,
    units: settings.units,
    currency: settings.currency,
    num_records_per_page: settings.numRecordsPerPage,
    public_shareable_links: settings.publicShareableLinks,
    public_shareable_links_user_info: settings.publicShareableLinksUserInfo,
    signup_enabled: settings.signupEnabled,
    signup_sso_enabled: settings.signupSsoEnabled,
    signup_require_admin_approval: settings.signupRequireAdminApproval,
    signup_require_email_verification: settings.signupRequireEmailVerification,
    sso_enabled: settings.ssoEnabled,
    local_login_enabled: settings.localLoginEnabled,
    sso_auto_redirect: settings.ssoAutoRedirect,
    tileserver_url: settings.tileserverUrl,
    tileserver_attribution: settings.tileserverAttribution,
    tileserver_regenerate_thumbnails_on_change: settings.tileserverRegenerateThumbnailsOnChange,
    map_background_color: settings.mapBackgroundColor,
    password_length_regular_users: settings.passwordLengthRegularUsers,
    password_length_admin_users: settings.passwordLengthAdminUsers,
    password_breach_check_enabled: settings.passwordBreachCheckEnabled,
    require_mfa: settings.requireMfa,
    geocoding_service: settings.geocodingService,
    geocoding_host: settings.geocodingHost,
    geocoding_path: settings.geocodingPath,
    geocoding_use_https: settings.geocodingUseHttps,
    geocoding_rate_limit: settings.geocodingRateLimit,
    geocoding_api_key_header: settings.geocodingApiKeyHeader,
    session_idle_timeout_enabled: settings.sessionIdleTimeoutEnabled,
    session_idle_timeout_hours: settings.sessionIdleTimeoutHours,
    session_absolute_timeout_hours: settings.sessionAbsoluteTimeoutHours,
    access_token_expire_minutes: settings.accessTokenExpireMinutes,
    refresh_token_expire_days: settings.refreshTokenExpireDays,
    api_key_max_lifetime_days: settings.apiKeyMaxLifetimeDays,
    read_notification_retention_days: settings.readNotificationRetentionDays,
    bulk_import_folder_scan_enabled: settings.bulkImportFolderScanEnabled,
    activity_photos_webp_enabled: settings.activityPhotosWebpEnabled,
    default_activity_visibility: settings.defaultActivityVisibility,
    default_hide_activity_start_time: settings.defaultHideActivityStartTime,
    default_hide_activity_location: settings.defaultHideActivityLocation,
    default_hide_activity_map: settings.defaultHideActivityMap,
    default_hide_activity_hr: settings.defaultHideActivityHr,
    default_hide_activity_power: settings.defaultHideActivityPower,
    default_hide_activity_cadence: settings.defaultHideActivityCadence,
    default_hide_activity_elevation: settings.defaultHideActivityElevation,
    default_hide_activity_speed: settings.defaultHideActivitySpeed,
    default_hide_activity_pace: settings.defaultHideActivityPace,
    default_hide_activity_laps: settings.defaultHideActivityLaps,
    default_hide_activity_workout_sets_steps: settings.defaultHideActivityWorkoutSetsSteps,
    default_hide_activity_gear: settings.defaultHideActivityGear,
    default_hide_activity_photos: settings.defaultHideActivityPhotos,
    default_hide_activity_calories: settings.defaultHideActivityCalories,
    default_discoverable: settings.defaultDiscoverable,
    default_goal_completions_shared: settings.defaultGoalCompletionsShared,
    default_streak_shared: settings.defaultStreakShared,
    activity_file_retention: settings.activityFileRetention,
    activity_file_retention_days: settings.activityFileRetentionDays,
    // Omitted keeps the stored key; the backend never returns it, so it cannot round-trip.
    ...(settings.tileserverApiKey !== undefined && {
      tileserver_api_key: settings.tileserverApiKey,
    }),
    ...(settings.geocodingApiKey !== undefined && {
      geocoding_api_key: settings.geocodingApiKey,
    }),
  }
}

/**
 * Fetches the full server settings (admin scope `server-settings:read`). The
 * tile-server API key is never returned, only whether one is stored.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The server settings, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchServerSettings(signal?: AbortSignal): Promise<ServerSettings> {
  const dto = await apiFetch<ServerSettingsDto>('/server-settings', { signal })
  return mapServerSettings(dto)
}

/**
 * Fetches the available tile-server presets (public endpoint).
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The tile-map presets, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchTileMapsTemplates(signal?: AbortSignal): Promise<TileMapsTemplate[]> {
  const dtos = await apiFetch<TileMapsTemplateDto[] | null>(
    '/public/server-settings/tile-maps-templates',
    {
      signal,
    },
  )
  return (dtos ?? []).map(mapTileMapsTemplate)
}

/**
 * Updates the server settings (admin scope `server-settings:write`). The whole
 * record is sent; the backend validates the tile-server URL and may reject the
 * change with a `422`. A change to a security-relevant setting needs the administrator's own step-up.
 *
 * @param settings - The full settings to persist.
 * @param stepUp - The administrator's step-up credentials, or `null` when no security-relevant setting changes.
 * @returns The updated server settings, mapped to the clean model.
 * @throws {HttpError} When the request fails (e.g. invalid tile-server URL, `403` when the step-up is refused), including 412 when the copy is stale.
 */
export async function updateServerSettings(
  settings: ServerSettingsUpdate,
  stepUp: StepUpInput | null,
): Promise<ServerSettings> {
  const dto = await apiFetch<ServerSettingsDto>('/server-settings', {
    method: 'PUT',
    headers: ifMatchHeaders(settings.version),
    body: JSON.stringify(toServerSettingsWire(settings, stepUp)),
  })
  return mapServerSettings(dto)
}

/**
 * Uploads a custom login-screen photo (admin scope `server-settings:write`).
 * The file is sent as multipart form data under the `file` field; the backend
 * validates it (PNG image) and stores it under a server-generated name, so the
 * caller's filename is never used to build a path.
 *
 * @param file - The PNG image to upload.
 * @returns The stored photo's version, which identifies the image for cache busting.
 * @throws {HttpError} When the upload fails (e.g. wrong file type).
 */
export async function uploadLoginPhoto(file: File): Promise<LoginPhotoDto> {
  const formData = new FormData()
  formData.append('file', file)
  return apiFetch<LoginPhotoDto>('/server-settings/login-photo', {
    method: 'PUT',
    body: formData,
    timeoutMs: 0,
  })
}

/**
 * Removes the custom login-screen photo (admin scope `server-settings:write`).
 *
 * @throws {HttpError} When the deletion fails.
 */
export async function deleteLoginPhoto(): Promise<void> {
  await apiFetch('/server-settings/login-photo', {
    method: 'DELETE',
    responseType: 'void',
  })
}

/**
 * Sends a test email to the calling admin's own address (admin scope
 * `server-settings:write`). The send is synchronous, so a failure surfaces the
 * mail server's failure category and SMTP status code in the error detail.
 *
 * @throws {HttpError} `503` when email is not configured, `502` when the mail
 *   server did not accept the message.
 */
export async function sendTestEmail(): Promise<void> {
  await apiFetch<void>('/server-settings/email/test', { method: 'POST', responseType: 'void' })
}

/**
 * Maps a raw `MailSettingsAdminRead` payload to the clean {@link MailSettings} model.
 *
 * @param dto - Raw mail-settings payload from the backend.
 * @returns The normalized mail-settings model.
 */
export function mapMailSettings(dto: MailSettingsDto): MailSettings {
  return {
    version: dto.version,
    host: dto.host,
    port: dto.port,
    security: dto.security,
    username: dto.username,
    fromAddress: dto.from_address,
    passwordSet: dto.password_set,
    emailStatus: dto.email_status,
  }
}

/**
 * Rebuilds the full editable wire payload from a {@link MailSettingsUpdate}. Every
 * field is sent because the edit endpoint forbids extra fields and replaces the
 * whole record; only the password may be left out. Deriving the return type from
 * the generated schema turns a missing field into a compile error.
 *
 * @param settings - The mail settings to persist.
 * @param stepUp - The administrator's step-up credentials.
 * @returns The snake-cased editable body; it carries the password only when one is being set or removed.
 */
export function toMailSettingsWire(
  settings: MailSettingsUpdate,
  stepUp: StepUpInput,
): MailSettingsEditDto {
  return {
    host: settings.host,
    port: settings.port,
    security: settings.security,
    username: settings.username,
    from_address: settings.fromAddress,
    // Omitted keeps the stored password; the backend never returns it, so it cannot round-trip.
    ...(settings.password !== undefined && { password: settings.password }),
    step_up: toStepUpWire(stepUp),
  }
}

/**
 * Fetches the mail server settings (admin scope `server-settings:read`). The
 * password is never returned, only whether one is stored.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The mail settings, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchMailSettings(signal?: AbortSignal): Promise<MailSettings> {
  const dto = await apiFetch<MailSettingsDto>('/server-settings/email/settings', { signal })
  return mapMailSettings(dto)
}

/**
 * Updates the mail server settings (admin scope `server-settings:write`). The
 * backend validates the configuration. Needs the administrator's own step-up.
 *
 * @param settings - The mail settings to persist.
 * @param stepUp - The administrator's step-up credentials.
 * @returns The updated mail settings, mapped to the clean model.
 * @throws {HttpError} `400` when the configuration is not usable, `403` when the step-up is refused, `412` when the copy is stale.
 */
export async function updateMailSettings(
  settings: MailSettingsUpdate,
  stepUp: StepUpInput,
): Promise<MailSettings> {
  const dto = await apiFetch<MailSettingsDto>('/server-settings/email/settings', {
    method: 'PUT',
    headers: ifMatchHeaders(settings.version),
    body: JSON.stringify(toMailSettingsWire(settings, stepUp)),
  })
  return mapMailSettings(dto)
}

/**
 * Fetches records from the end of the server log (admin scope `server-settings:logs`).
 *
 * @param filters - Severity and text filters.
 * @param cursor - `next_cursor` of an earlier page to read only newer records, or null for the newest.
 * @param signal - Optional abort signal for cancellation.
 * @returns The matching records (`items`), oldest first, and `next_cursor`.
 * @throws {HttpError} When the request fails (404 when the viewer is unavailable).
 */
export async function fetchLogs(
  filters: LogFilters,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<LogPage> {
  const params = new URLSearchParams()
  if (filters.level) {
    params.set('level', filters.level)
  }
  if (filters.search) {
    params.set('message_contains', filters.search)
  }
  if (cursor !== null) {
    params.set('cursor', cursor)
  }
  return apiFetch<LogPage>(`/server-settings/logs?${params}`, { signal })
}

/**
 * Downloads the current server log file (admin scope `server-settings:logs`).
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The log file as a {@link Blob}.
 * @throws {HttpError} When the request fails.
 */
export async function downloadLogs(signal?: AbortSignal): Promise<Blob> {
  return apiFetch<Blob>('/server-settings/logs/download', {
    responseType: 'blob',
    timeoutMs: 0,
    signal,
  })
}

/**
 * Empties the server log and deletes its rotated backups (admin scope
 * `server-settings:logs-clear`, step-up gated). The backend records the action in the new log.
 *
 * @param stepUp - The administrator's step-up credentials.
 * @throws {HttpError} When the request fails (403 step-up).
 */
export async function clearLogs(stepUp: StepUpInput): Promise<void> {
  await apiFetch('/server-settings/logs/clear', {
    method: 'POST',
    body: JSON.stringify({ step_up: toStepUpWire(stepUp) } satisfies StepUpRequestDto),
    responseType: 'void',
  })
}
