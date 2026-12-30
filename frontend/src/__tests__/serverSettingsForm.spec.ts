import { defineComponent, h } from 'vue'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { HttpError } from '@/services/http'
import { mapServerSettings } from '@/features/serverSettings/services/serverSettings'
import type { ServerSettingsDto } from '@/features/serverSettings/types'
import { useServerSettingsForm } from '@/features/serverSettings/composables/useServerSettingsForm'

vi.mock('@/composables/useToasts', () => ({ useToasts: () => ({}) }))
vi.mock('@/features/security/composables/useIdpStepUp', () => ({
  isStepUpFailed: vi.fn<() => boolean>(),
  isStepUpLocked: vi.fn<() => boolean>(),
  useIdpReauthChallenge: () => vi.fn<() => boolean>(),
}))
vi.mock('@/features/serverSettings/composables/useMailStepUpResume', () => ({
  useSettingsStepUpResume: () => undefined,
}))
const mutateAsync = vi.fn<(input: { settings: object }) => Promise<void>>()
vi.mock('@/features/serverSettings/composables/useServerSettings', () => ({
  useUpdateServerSettingsMutation: () => ({
    isPending: { value: false },
    mutateAsync,
  }),
}))
vi.mock('@/features/security/composables/useAdminStepUp', () => ({
  useResumeOnce: vi.fn<() => void>(),
}))

/** Builds a full settings wire payload with the session policy given. */
function makeSettings(overrides: Partial<ServerSettingsDto>) {
  return mapServerSettings({
    id: 1,
    version: 1,
    units: 'metric',
    currency: 'euro',
    num_records_per_page: 25,
    public_shareable_links: false,
    public_shareable_links_user_info: false,
    login_photo_set: false,
    signup_enabled: false,
    signup_sso_enabled: false,
    signup_require_admin_approval: true,
    signup_require_email_verification: true,
    sso_enabled: false,
    local_login_enabled: true,
    sso_auto_redirect: false,
    tileserver_url: 'https://tile.test/{z}/{x}/{y}.png',
    tileserver_attribution: '© Test',
    tileserver_api_key_set: false,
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
    bulk_import_folder_scan_enabled: false,
    activity_photos_webp_enabled: false,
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
    step_up_fields: [],
    logs_viewer_enabled: true,
    admin_console_url: null,
    ...overrides,
  })
}

/**
 * Mounts the form composable with the given session policy.
 *
 * @param overrides - The settings to change from the defaults.
 * @returns The form state.
 */
function mountForm(overrides: Partial<ServerSettingsDto>) {
  let form!: ReturnType<typeof useServerSettingsForm>
  const Host = defineComponent({
    setup() {
      form = useServerSettingsForm({ settings: makeSettings(overrides), templates: [] })
      return () => h('div')
    },
  })
  mount(Host, { global: { plugins: [i18n] } })
  return form
}

describe('session policy validation', () => {
  it('refuses an access token lifetime that is not shorter than the enforced idle timeout', () => {
    const form = mountForm({
      session_idle_timeout_enabled: true,
      session_idle_timeout_hours: 1,
      access_token_expire_minutes: 60,
    })

    expect(form.validateField('accessTokenExpireMinutes')).toBe(
      i18n.global.t('settings.server.session.accessNotBelowIdle'),
    )
  })

  it('accepts an access token lifetime shorter than the enforced idle timeout', () => {
    const form = mountForm({
      session_idle_timeout_enabled: true,
      session_idle_timeout_hours: 1,
      access_token_expire_minutes: 59,
    })

    expect(form.validateField('accessTokenExpireMinutes')).toBeNull()
  })

  it('does not limit the access token lifetime while the idle timeout is off', () => {
    const form = mountForm({
      session_idle_timeout_enabled: false,
      session_idle_timeout_hours: 1,
      access_token_expire_minutes: 1440,
    })

    expect(form.validateField('accessTokenExpireMinutes')).toBeNull()
  })
})

describe('step-up for the geocoding and tile server settings', () => {
  const stepUpFields = [
    'geocoding_service',
    'geocoding_host',
    'geocoding_path',
    'geocoding_use_https',
    'geocoding_api_key_header',
    'tileserver_url',
  ]
  const edits = [
    ['geocodingService', 'photon'],
    ['geocodingHost', 'nominatim.example.com'],
    ['geocodingPath', '/v1/photon'],
    ['geocodingUseHttps', false],
    ['geocodingApiKeyHeader', 'X-Api-Key'],
    ['tileserverUrl', 'https://other.test/{z}/{x}/{y}.png'],
  ] as const

  it.each(edits)('asks for the step-up instead of saving when %s changes', async (field, value) => {
    mutateAsync.mockClear()
    const form = mountForm({ step_up_fields: stepUpFields })

    form.setFieldValue(field, value)
    await form.handleSubmit()

    expect(form.isStepUpOpen.value).toBe(true)
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it('saves without a step-up when only the geocoding rate limit changes', async () => {
    mutateAsync.mockClear()
    const form = mountForm({ step_up_fields: stepUpFields })

    form.setFieldValue('geocodingRateLimit', '2')
    await form.handleSubmit()

    expect(form.isStepUpOpen.value).toBe(false)
    expect(mutateAsync).toHaveBeenCalledOnce()
  })
})

describe('the tile server API key', () => {
  const keyed: Partial<ServerSettingsDto> = {
    tileserver_url: 'https://tiles.test/light/{z}/{x}/{y}.png',
    tileserver_api_key_set: true,
  }
  const OTHER_SERVER = 'https://other.test/{z}/{x}/{y}.png'

  it('asks for the stored key again when the tile server changes', async () => {
    mutateAsync.mockReset()
    const form = mountForm(keyed)

    form.setFieldValue('tileserverUrl', OTHER_SERVER)
    await form.handleSubmit()

    expect(form.errors.value.tileserverApiKey).toBe(
      i18n.global.t('settings.server.geocoding.apiKeyReenter'),
    )
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it.each([
    [
      'another style of the same server',
      { tileserverUrl: 'https://Tiles.test/dark/{z}/{x}/{y}.png' },
    ],
    [
      'another server with the key entered',
      { tileserverUrl: OTHER_SERVER, tileserverApiKey: 'key' },
    ],
    [
      'another server with the key removed',
      { tileserverUrl: OTHER_SERVER, removeTileserverApiKey: true },
    ],
  ])('takes %s', async (_case, changes) => {
    mutateAsync.mockReset()
    const form = mountForm(keyed)

    Object.assign(form.values, changes)
    await form.handleSubmit()

    expect(form.errors.value.tileserverApiKey).toBeFalsy()
  })

  it('takes another server while no key is stored', async () => {
    mutateAsync.mockReset()
    const form = mountForm({ ...keyed, tileserver_api_key_set: false })

    form.setFieldValue('tileserverUrl', OTHER_SERVER)
    await form.handleSubmit()

    expect(form.errors.value.tileserverApiKey).toBeFalsy()
  })
})

describe('the geocoding API key', () => {
  const hosted: Partial<ServerSettingsDto> = {
    geocoding_service: 'photon',
    geocoding_host: 'photon.example.org',
    geocoding_path: '/v1/photon',
    geocoding_api_key_header: 'X-Api-Key',
    geocoding_api_key_set: true,
  }
  const text = (key: string) => i18n.global.t(`settings.server.geocoding.${key}`)

  it('saves a hosted service with its path, key and header', async () => {
    mutateAsync.mockReset()
    const form = mountForm({ geocoding_service: 'photon' })

    form.setFieldValue('geocodingHost', 'app.chibigeo.com')
    form.setFieldValue('geocodingPath', 'v1/photon/')
    form.setFieldValue('geocodingApiKey', 'geo-key')
    form.setFieldValue('geocodingApiKeyHeader', ' X-Api-Key ')
    await form.handleSubmit()

    expect(mutateAsync.mock.calls[0]?.[0].settings).toMatchObject({
      geocodingHost: 'app.chibigeo.com',
      geocodingPath: '/v1/photon',
      geocodingApiKey: 'geo-key',
      geocodingApiKeyHeader: 'X-Api-Key',
    })
  })

  it.each([
    ['geocodingService', 'nominatim'],
    ['geocodingHost', 'other.example.org'],
    ['geocodingPath', ''],
  ] as const)('asks for the stored key again when %s changes', async (field, value) => {
    mutateAsync.mockReset()
    const form = mountForm(hosted)

    form.setFieldValue(field, value)
    await form.handleSubmit()

    expect(form.errors.value.geocodingApiKey).toBe(text('apiKeyReenter'))
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it('asks for a stored key again when a header would start sending it', async () => {
    mutateAsync.mockReset()
    const form = mountForm({ ...hosted, geocoding_api_key_header: null })

    form.setFieldValue('geocodingApiKeyHeader', 'X-Api-Key')
    await form.handleSubmit()

    expect(form.errors.value.geocodingApiKey).toBe(text('apiKeyReenter'))
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it.each([
    ['entered again', 'geocodingApiKey', 'geo-key'],
    ['removed', 'removeGeocodingApiKey', true],
  ] as const)('saves a change of host with the key %s', async (_case, field, value) => {
    mutateAsync.mockReset()
    const form = mountForm(hosted)

    form.setFieldValue('geocodingHost', 'other.example.org')
    form.setFieldValue(field, value)
    await form.handleSubmit()

    expect(mutateAsync).toHaveBeenCalledOnce()
  })

  it('keeps the stored key when the server is written differently but is the same', async () => {
    mutateAsync.mockReset()
    const form = mountForm(hosted)

    form.setFieldValue('geocodingHost', 'Photon.Example.org')
    form.setFieldValue('geocodingPath', 'v1/photon/')
    await form.handleSubmit()

    expect(mutateAsync).toHaveBeenCalledOnce()
  })

  it('asks for the header of a new key', async () => {
    mutateAsync.mockReset()
    const form = mountForm({ geocoding_service: 'photon' })

    form.setFieldValue('geocodingApiKey', 'geo-key')
    await form.handleSubmit()

    expect(form.errors.value.geocodingApiKeyHeader).toBe(text('apiKeyHeaderRequired'))
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it('refuses to send the key over plain HTTP', async () => {
    mutateAsync.mockReset()
    const form = mountForm(hosted)

    form.setFieldValue('geocodingUseHttps', false)
    await form.handleSubmit()

    expect(form.errors.value.geocodingApiKey).toBe(text('apiKeyNeedsHttps'))
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it.each([
    ['geocodingPath', '/v1?key=x', 'pathInvalid'],
    ['geocodingPath', '/../admin', 'pathInvalid'],
    ['geocodingApiKeyHeader', 'X Api Key', 'apiKeyHeaderInvalid'],
  ] as const)('refuses %s set to %s', async (field, value, message) => {
    mutateAsync.mockReset()
    const form = mountForm({})

    form.setFieldValue(field, value)
    await form.handleSubmit()

    expect(form.errors.value[field]).toBe(text(message))
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it('needs a key for geocode.maps.co and leaves the hidden fields as they are stored', async () => {
    mutateAsync.mockReset()
    const form = mountForm({})

    form.setFieldValue('geocodingPath', '/v1?bad')
    form.setFieldValue('geocodingService', 'geocode')
    await form.handleSubmit()
    expect(form.errors.value.geocodingApiKey).toBe(text('apiKeyRequired'))

    form.setFieldValue('geocodingApiKey', 'geo-key')
    await form.handleSubmit()
    expect(mutateAsync.mock.calls[0]?.[0].settings).toMatchObject({
      geocodingPath: null,
      geocodingApiKeyHeader: null,
    })
  })
})

describe('a 422 from the server', () => {
  it('shows the refusal on the field it names and keeps the form', async () => {
    mutateAsync.mockReset()
    mutateAsync.mockRejectedValue(
      new HttpError(
        422,
        'Unprocessable Content',
        null,
        'urn:endurain:error:validation-failed',
        null,
        [{ field: 'body.geocoding_rate_limit', message: 'm', type: 'less_than_equal' }],
      ),
    )
    const form = mountForm({})

    form.setFieldValue('geocodingRateLimit', '2')
    await form.handleSubmit()

    expect(form.errors.value.geocodingRateLimit).toBe(i18n.global.t('app.fieldError.tooLarge'))
  })
})
