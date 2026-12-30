import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  MailSettingsDto,
  ServerSettingsDto,
  TileMapsTemplateDto,
} from '@/features/serverSettings/types'

import { apiFetch } from '@/services/http'
import {
  deleteLoginPhoto,
  fetchMailSettings,
  fetchServerSettings,
  fetchTileMapsTemplates,
  mapMailSettings,
  mapServerSettings,
  mapTileMapsTemplate,
  sendTestEmail,
  toMailSettingsWire,
  toServerSettingsWire,
  updateMailSettings,
  updateServerSettings,
  uploadLoginPhoto,
} from '@/features/serverSettings/services/serverSettings'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** Builds a full `ServerSettingsRead` wire payload, overridable per case. */
function makeSettingsDto(overrides: Partial<ServerSettingsDto> = {}): ServerSettingsDto {
  return {
    id: 1,
    version: 3,
    units: 'metric',
    currency: 'euro',
    num_records_per_page: 25,
    public_shareable_links: false,
    public_shareable_links_user_info: false,
    login_photo_set: true,
    signup_enabled: false,
    signup_sso_enabled: false,
    signup_require_admin_approval: true,
    signup_require_email_verification: true,
    sso_enabled: false,
    local_login_enabled: true,
    sso_auto_redirect: false,
    tileserver_url: 'https://tile.test/{z}/{x}/{y}.png',
    tileserver_attribution: '© Test',
    tileserver_api_key_set: true,
    tileserver_regenerate_thumbnails_on_change: false,
    map_background_color: '#dddddd',
    password_length_regular_users: 8,
    password_length_admin_users: 12,
    password_breach_check_enabled: false,
    require_mfa: 'off',
    geocoding_service: 'nominatim',
    geocoding_host: null,
    geocoding_path: null,
    geocoding_use_https: true,
    geocoding_rate_limit: 1,
    geocoding_api_key_header: null,
    session_idle_timeout_enabled: false,
    session_idle_timeout_hours: 1,
    session_absolute_timeout_hours: 24,
    access_token_expire_minutes: 15,
    refresh_token_expire_days: 7,
    api_key_max_lifetime_days: 365,
    read_notification_retention_days: 90,
    bulk_import_folder_scan_enabled: true,
    activity_photos_webp_enabled: true,
    activity_detail_days: 0,
    health_detail_days: 0,
    media_quota_bytes: 0,
    bulk_import_allowed: true,
    default_activity_visibility: 'private',
    default_hide_activity_start_time: false,
    default_hide_activity_location: false,
    default_hide_activity_map: false,
    default_hide_activity_hr: false,
    default_hide_activity_power: false,
    default_hide_activity_cadence: false,
    default_hide_activity_elevation: false,
    default_hide_activity_speed: false,
    default_hide_activity_pace: false,
    default_hide_activity_laps: false,
    default_hide_activity_workout_sets_steps: false,
    default_hide_activity_gear: false,
    default_hide_activity_photos: false,
    default_hide_activity_calories: false,
    default_discoverable: true,
    default_goal_completions_shared: false,
    default_streak_shared: false,
    activity_file_retention: 'forever',
    activity_file_retention_days: 365,
    audit_retention_days: 90,
    audit_legal_hold: false,
    event_log_retention_days: 90,
    jobs_retention_days: 90,
    geocoding_api_key_set: false,
    step_up_fields: ['sso_enabled'],
    logs_viewer_enabled: true,
    admin_console_url: null,
    ...overrides,
  }
}

/** Builds a full `MailSettingsAdminRead` wire payload, overridable per case. */
function makeMailDto(overrides: Partial<MailSettingsDto> = {}): MailSettingsDto {
  return {
    id: 1,
    version: 2,
    host: 'mail.example.com',
    port: 587,
    security: 'starttls',
    username: 'me@example.com',
    from_address: null,
    password_set: true,
    email_status: { configured: false, problems: ['Host is not set'] },
    ...overrides,
  }
}

/** Builds a full `TileMapsTemplate` wire payload, overridable per case. */
function makeTemplateDto(overrides: Partial<TileMapsTemplateDto> = {}): TileMapsTemplateDto {
  return {
    template_id: 'openstreetmap',
    name: 'OpenStreetMap',
    url_template: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution: '© OpenStreetMap',
    map_background_color: '#aad3df',
    requires_api_key_frontend: false,
    requires_api_key_backend: false,
    ...overrides,
  }
}

describe('mapServerSettings', () => {
  it('maps the wire shape to the clean camel-cased model', () => {
    expect(mapServerSettings(makeSettingsDto())).toEqual({
      id: 1,
      version: 3,
      units: 'metric',
      currency: 'euro',
      numRecordsPerPage: 25,
      publicShareableLinks: false,
      publicShareableLinksUserInfo: false,
      loginPhotoSet: true,
      signupEnabled: false,
      signupSsoEnabled: false,
      signupRequireAdminApproval: true,
      signupRequireEmailVerification: true,
      ssoEnabled: false,
      localLoginEnabled: true,
      ssoAutoRedirect: false,
      tileserverUrl: 'https://tile.test/{z}/{x}/{y}.png',
      tileserverAttribution: '© Test',
      tileserverApiKeySet: true,
      tileserverRegenerateThumbnailsOnChange: false,
      mapBackgroundColor: '#dddddd',
      passwordLengthRegularUsers: 8,
      passwordLengthAdminUsers: 12,
      passwordBreachCheckEnabled: false,
      requireMfa: 'off',
      geocodingService: 'nominatim',
      geocodingHost: null,
      geocodingPath: null,
      geocodingUseHttps: true,
      geocodingRateLimit: 1,
      geocodingApiKeyHeader: null,
      sessionIdleTimeoutEnabled: false,
      sessionIdleTimeoutHours: 1,
      sessionAbsoluteTimeoutHours: 24,
      accessTokenExpireMinutes: 15,
      refreshTokenExpireDays: 7,
      apiKeyMaxLifetimeDays: 365,
      readNotificationRetentionDays: 90,
      bulkImportFolderScanEnabled: true,
      activityPhotosWebpEnabled: true,
      defaultActivityVisibility: 'private',
      defaultHideActivityStartTime: false,
      defaultHideActivityLocation: false,
      defaultHideActivityMap: false,
      defaultHideActivityHr: false,
      defaultHideActivityPower: false,
      defaultHideActivityCadence: false,
      defaultHideActivityElevation: false,
      defaultHideActivitySpeed: false,
      defaultHideActivityPace: false,
      defaultHideActivityLaps: false,
      defaultHideActivityWorkoutSetsSteps: false,
      defaultHideActivityGear: false,
      defaultHideActivityPhotos: false,
      defaultHideActivityCalories: false,
      defaultDiscoverable: true,
      defaultGoalCompletionsShared: false,
      defaultStreakShared: false,
      activityFileRetention: 'forever',
      activityFileRetentionDays: 365,
      geocodingApiKeySet: false,
      stepUpFields: ['ssoEnabled'],
      logsViewerEnabled: true,
      adminConsoleUrl: null,
    })
  })

  it('exposes only whether an API key is stored', () => {
    expect(mapServerSettings(makeSettingsDto()).tileserverApiKeySet).toBe(true)
    expect(mapServerSettings(makeSettingsDto()) as object).not.toHaveProperty('tileserverApiKey')
    expect(mapServerSettings(makeSettingsDto()) as object).not.toHaveProperty('geocodingApiKey')
    expect(
      mapServerSettings(makeSettingsDto({ geocoding_api_key_set: true })).geocodingApiKeySet,
    ).toBe(true)
  })
})

describe('mapServerSettings step-up fields', () => {
  it('camel-cases the names the server lists', () => {
    const dto = makeSettingsDto({
      step_up_fields: ['signup_sso_enabled', 'api_key_max_lifetime_days'],
    })
    expect(mapServerSettings(dto).stepUpFields).toEqual([
      'signupSsoEnabled',
      'apiKeyMaxLifetimeDays',
    ])
  })

  it('drops a name the settings do not have', () => {
    const dto = makeSettingsDto({ step_up_fields: ['sso_enabled', 'not_a_setting'] })
    expect(mapServerSettings(dto).stepUpFields).toEqual(['ssoEnabled'])
  })

  it('is not sent back with the edit', () => {
    const wire = toServerSettingsWire(mapServerSettings(makeSettingsDto()), null)
    expect(wire).not.toHaveProperty('step_up_fields')
  })
})

describe('mapTileMapsTemplate', () => {
  it('maps the wire shape to the clean model', () => {
    expect(mapTileMapsTemplate(makeTemplateDto())).toEqual({
      templateId: 'openstreetmap',
      name: 'OpenStreetMap',
      urlTemplate: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
      attribution: '© OpenStreetMap',
      mapBackgroundColor: '#aad3df',
      requiresApiKeyFrontend: false,
      requiresApiKeyBackend: false,
    })
  })
})

describe('toServerSettingsWire', () => {
  it('round-trips every editable field so the full record is replaced', () => {
    const settings = mapServerSettings(makeSettingsDto())
    const {
      id: _id,
      version: _version,
      login_photo_set: _loginPhotoSet,
      tileserver_api_key_set: _keySet,
      geocoding_api_key_set: _geoKeySet,
      step_up_fields: _stepUpFields,
      logs_viewer_enabled: _logsViewerEnabled,
      admin_console_url: _adminConsoleUrl,
      audit_retention_days: _auditRetentionDays,
      audit_legal_hold: _auditLegalHold,
      event_log_retention_days: _eventLogRetentionDays,
      jobs_retention_days: _jobsRetentionDays,
      activity_detail_days: _activityDetailDays,
      health_detail_days: _healthDetailDays,
      media_quota_bytes: _mediaQuotaBytes,
      bulk_import_allowed: _bulkImportAllowed,
      ...editable
    } = makeSettingsDto()
    expect(toServerSettingsWire(settings, null)).toEqual({ ...editable, step_up: null })
  })

  it('omits the API key to keep it, and sends null to remove it', () => {
    const settings = mapServerSettings(makeSettingsDto())
    expect(toServerSettingsWire(settings, null)).not.toHaveProperty('tileserver_api_key')
    expect(toServerSettingsWire({ ...settings, tileserverApiKey: null }, null)).toHaveProperty(
      'tileserver_api_key',
      null,
    )
    expect(toServerSettingsWire({ ...settings, tileserverApiKey: 'new-key' }, null)).toHaveProperty(
      'tileserver_api_key',
      'new-key',
    )
  })

  it('omits the geocoding key to keep it, and sends null to remove it', () => {
    const settings = mapServerSettings(makeSettingsDto())
    expect(toServerSettingsWire(settings, null)).not.toHaveProperty('geocoding_api_key')
    expect(toServerSettingsWire({ ...settings, geocodingApiKey: null }, null)).toHaveProperty(
      'geocoding_api_key',
      null,
    )
    expect(toServerSettingsWire({ ...settings, geocodingApiKey: 'geo-key' }, null)).toHaveProperty(
      'geocoding_api_key',
      'geo-key',
    )
  })

  it('sends the session policy fields', () => {
    const wire = toServerSettingsWire(
      mapServerSettings(
        makeSettingsDto({ session_idle_timeout_enabled: true, access_token_expire_minutes: 30 }),
      ),
      null,
    )
    expect(wire).toMatchObject({
      session_idle_timeout_enabled: true,
      session_idle_timeout_hours: 1,
      session_absolute_timeout_hours: 24,
      access_token_expire_minutes: 30,
      refresh_token_expire_days: 7,
      api_key_max_lifetime_days: 365,
      read_notification_retention_days: 90,
      bulk_import_folder_scan_enabled: true,
      activity_photos_webp_enabled: true,
      activity_file_retention: 'forever',
      activity_file_retention_days: 365,
    })
  })

  it('leaves out the audit retention and the legal hold, which the server then keeps', () => {
    const wire = toServerSettingsWire(
      mapServerSettings(makeSettingsDto({ audit_retention_days: 365, audit_legal_hold: true })),
      null,
    )
    expect(wire).not.toHaveProperty('audit_retention_days')
    expect(wire).not.toHaveProperty('audit_legal_hold')
  })

  it('leaves out the event log and job retentions, which the server then keeps', () => {
    const wire = toServerSettingsWire(
      mapServerSettings(makeSettingsDto({ event_log_retention_days: 0, jobs_retention_days: 365 })),
      null,
    )
    expect(wire).not.toHaveProperty('event_log_retention_days')
    expect(wire).not.toHaveProperty('jobs_retention_days')
  })

  it('sends the breached-password check switch', () => {
    const wire = toServerSettingsWire(
      mapServerSettings(makeSettingsDto({ password_breach_check_enabled: true })),
      null,
    )
    expect(wire).toHaveProperty('password_breach_check_enabled', true)
  })

  it('sends the MFA requirement', () => {
    const wire = toServerSettingsWire(
      mapServerSettings(makeSettingsDto({ require_mfa: 'administrators' })),
      null,
    )
    expect(wire).toHaveProperty('require_mfa', 'administrators')
  })

  it('sends the single sign-on sign-up switch', () => {
    const wire = toServerSettingsWire(
      mapServerSettings(makeSettingsDto({ signup_sso_enabled: true })),
      null,
    )
    expect(wire).toHaveProperty('signup_sso_enabled', true)
  })

  it('never sends the key-stored flags', () => {
    const wire = toServerSettingsWire(mapServerSettings(makeSettingsDto()), null)
    expect(wire).not.toHaveProperty('geocoding_api_key_set')
  })

  it('never sends the read-only id or login-photo flag', () => {
    const wire = toServerSettingsWire(mapServerSettings(makeSettingsDto()), null)
    expect(wire).not.toHaveProperty('id')
    expect(wire).not.toHaveProperty('login_photo_set')
  })
})

describe('server settings service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('fetchServerSettings reads the admin endpoint and maps the response', async () => {
    vi.mocked(apiFetch).mockResolvedValue(makeSettingsDto())

    const settings = await fetchServerSettings()

    expect(apiFetch).toHaveBeenCalledWith('/server-settings', { signal: undefined })
    expect(settings.numRecordsPerPage).toBe(25)
  })

  it('fetchTileMapsTemplates maps the list and tolerates a null payload', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce([makeTemplateDto()])
    expect(await fetchTileMapsTemplates()).toHaveLength(1)
    expect(apiFetch).toHaveBeenCalledWith('/public/server-settings/tile-maps-templates', {
      signal: undefined,
    })

    vi.mocked(apiFetch).mockResolvedValueOnce(null)
    expect(await fetchTileMapsTemplates()).toEqual([])
  })

  it('updateServerSettings PUTs the full wire body', async () => {
    vi.mocked(apiFetch).mockResolvedValue(makeSettingsDto())
    const settings = mapServerSettings(makeSettingsDto({ signup_enabled: true }))

    await updateServerSettings(settings, null)

    expect(apiFetch).toHaveBeenCalledWith('/server-settings', {
      method: 'PUT',
      headers: { 'If-Match': '"3"' },
      body: JSON.stringify(toServerSettingsWire(settings, null)),
    })
  })

  it('updateServerSettings carries the administrator step-up in the body', async () => {
    vi.mocked(apiFetch).mockResolvedValue(makeSettingsDto())
    const settings = mapServerSettings(makeSettingsDto({ signup_enabled: true }))

    await updateServerSettings(settings, { currentPassword: 'admin-pw', mfaCode: null })

    const body = vi.mocked(apiFetch).mock.calls[0]?.[1]?.body
    expect((JSON.parse(body as string) as Record<string, unknown>).step_up).toEqual({
      current_password: 'admin-pw',
      mfa_code: null,
    })
  })

  it('uploadLoginPhoto posts the file as multipart form data and returns the photo version', async () => {
    let capturedBody: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      capturedBody = init?.body
      return Promise.resolve({ version: 4 })
    })
    const file = new File(['x'], 'login.png', { type: 'image/png' })

    await expect(uploadLoginPhoto(file)).resolves.toEqual({ version: 4 })

    expect(apiFetch).toHaveBeenCalledWith(
      '/server-settings/login-photo',
      expect.objectContaining({ method: 'PUT', timeoutMs: 0 }),
    )
    expect(vi.mocked(apiFetch).mock.calls[0]?.[1]).not.toHaveProperty('responseType')
    expect(capturedBody).toBeInstanceOf(FormData)
    expect((capturedBody as FormData).get('file')).toBe(file)
  })

  it('deleteLoginPhoto issues a DELETE', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteLoginPhoto()

    expect(apiFetch).toHaveBeenCalledWith('/server-settings/login-photo', {
      method: 'DELETE',
      responseType: 'void',
    })
  })

  it('sendTestEmail POSTs to the test endpoint and expects no body', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await sendTestEmail()

    expect(apiFetch).toHaveBeenCalledWith('/server-settings/email/test', {
      method: 'POST',
      responseType: 'void',
    })
  })
})

describe('mapMailSettings', () => {
  it('maps the wire shape to the clean camel-cased model', () => {
    expect(mapMailSettings(makeMailDto())).toEqual({
      version: 2,
      host: 'mail.example.com',
      port: 587,
      security: 'starttls',
      username: 'me@example.com',
      fromAddress: null,
      passwordSet: true,
      emailStatus: { configured: false, problems: ['Host is not set'] },
    })
  })

  it('exposes only whether a password is stored', () => {
    expect(mapMailSettings(makeMailDto())).not.toHaveProperty('password')
  })
})

describe('toMailSettingsWire', () => {
  const update = {
    version: 2,
    host: 'mail.example.com',
    port: 465,
    security: 'ssl' as const,
    username: null,
    fromAddress: 'noreply@example.com',
  }

  const stepUp = { currentPassword: 'admin-pw', mfaCode: null }

  it('sends every field so the full record is replaced, with the administrator step-up', () => {
    expect(toMailSettingsWire(update, stepUp)).toEqual({
      host: 'mail.example.com',
      port: 465,
      security: 'ssl',
      username: null,
      from_address: 'noreply@example.com',
      step_up: { current_password: 'admin-pw', mfa_code: null },
    })
  })

  it('omits the password to keep it, and sends null to remove it', () => {
    expect(toMailSettingsWire(update, stepUp)).not.toHaveProperty('password')
    expect(toMailSettingsWire({ ...update, password: null }, stepUp)).toHaveProperty(
      'password',
      null,
    )
    expect(toMailSettingsWire({ ...update, password: 'new-secret' }, stepUp)).toHaveProperty(
      'password',
      'new-secret',
    )
  })
})

describe('mail settings service requests', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('fetchMailSettings reads the mail settings endpoint and maps the response', async () => {
    vi.mocked(apiFetch).mockResolvedValue(makeMailDto())

    const settings = await fetchMailSettings()

    expect(apiFetch).toHaveBeenCalledWith('/server-settings/email/settings', { signal: undefined })
    expect(settings.passwordSet).toBe(true)
  })

  it('updateMailSettings PUTs the wire body and maps the response', async () => {
    vi.mocked(apiFetch).mockResolvedValue(makeMailDto({ port: 465 }))

    const settings = await updateMailSettings(
      {
        version: 2,
        host: 'mail.example.com',
        port: 465,
        security: 'ssl',
        username: null,
        fromAddress: null,
        password: 'new-secret',
      },
      { currentPassword: 'admin-pw', mfaCode: null },
    )

    expect(apiFetch).toHaveBeenCalledWith('/server-settings/email/settings', {
      method: 'PUT',
      headers: { 'If-Match': '"2"' },
      body: JSON.stringify({
        host: 'mail.example.com',
        port: 465,
        security: 'ssl',
        username: null,
        from_address: null,
        password: 'new-secret',
        step_up: { current_password: 'admin-pw', mfa_code: null },
      }),
    })
    expect(settings.port).toBe(465)
  })
})
