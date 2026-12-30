import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ProfileDto, PrivacySettings } from '@/features/auth/types'
import type { ProfileEditInput } from '@/features/profile/types'

import {
  fetchProfile,
  mapPrivacySettings,
  mapProfileDetails,
} from '@/features/auth/services/profile'
import { apiFetch } from '@/services/http'
import {
  deleteProfilePhoto,
  fetchAccountLimits,
  updatePrivacySettings,
  updateProfile,
  uploadProfilePhoto,
} from '@/features/profile/services/profile'

// Deterministic avatar URL resolution (mirrors the auth mappers test).
vi.mock('@/services/runtime', () => ({
  getBackendAssetUrl: (path: string) => `https://cdn.test/${path.replace(/^\/+/, '')}`,
}))

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** Builds a full `/profile` (`UserMe`) wire payload, overridable per case. */
function makeProfileDto(overrides: Partial<ProfileDto> = {}): ProfileDto {
  return {
    id: '00000000-0000-4000-8000-000000000005',
    version: 6,
    has_local_password: true,
    name: 'Ada Lovelace',
    username: 'ada',
    email: 'ada@example.com',
    access_type: 'regular',
    active: true,
    email_verified: true,
    external_auth_count: 0,
    mfa_enabled: false,
    pending_admin_approval: false,
    preferred_language: 'en',
    gender: 'female',
    units: 'metric',
    currency: 'euro',
    first_day_of_week: 'monday',
    city: 'London',
    birthdate: '1990-01-01',
    height: 170,
    photo_path: '/api/v1/users/5/photo?t=sig',
    default_activity_visibility: 'followers',
    hide_activity_start_time: true,
    hide_activity_location: false,
    hide_activity_map: false,
    hide_activity_hr: false,
    hide_activity_power: false,
    hide_activity_cadence: false,
    hide_activity_elevation: false,
    hide_activity_speed: false,
    hide_activity_pace: false,
    hide_activity_laps: false,
    hide_activity_workout_sets_steps: false,
    hide_activity_gear: true,
    hide_activity_photos: true,
    hide_activity_calories: true,
    ...overrides,
  }
}

describe('mapProfileDetails', () => {
  it('maps identity, privacy, and the derived avatar URL', () => {
    const profile = mapProfileDetails(makeProfileDto())
    expect(profile).toMatchObject({
      id: '00000000-0000-4000-8000-000000000005',
      name: 'Ada Lovelace',
      username: 'ada',
      email: 'ada@example.com',
      city: 'London',
      birthdate: '1990-01-01',
      gender: 'female',
      units: 'metric',
      currency: 'euro',
      height: 170,
      preferredLanguage: 'en',
      firstDayOfWeek: 'monday',
      dateFormat: null,
      timeFormat: null,
      accessType: 'regular',
      avatarUrl: 'https://cdn.test/api/v1/users/5/photo?t=sig',
    })
    expect(profile.hasLocalPassword).toBe(true)
    expect(profile.privacy.defaultActivityVisibility).toBe('followers')
    expect(profile.privacy.hideStartTime).toBe(true)
    expect(profile.privacy.hideGear).toBe(true)
    expect(profile.privacy.hidePhotos).toBe(true)
    expect(profile.privacy.hideCalories).toBe(true)
  })

  it('maps whether MFA is enabled', () => {
    expect(mapProfileDetails(makeProfileDto({ mfa_enabled: true })).mfaEnabled).toBe(true)
    expect(mapProfileDetails(makeProfileDto({ mfa_enabled: false })).mfaEnabled).toBe(false)
  })

  it('maps the athlete timezone, defaulting to null when unset', () => {
    expect(mapProfileDetails(makeProfileDto({ timezone: 'America/Los_Angeles' })).timezone).toBe(
      'America/Los_Angeles',
    )
    // Accounts that predate the setting have no value; null means "fall back to
    // the server timezone" for GPS-less activities.
    expect(mapProfileDetails(makeProfileDto({ timezone: null })).timezone).toBeNull()
    expect(mapProfileDetails(makeProfileDto()).timezone).toBeNull()
  })

  it('maps how Garmin Connect is linked, defaulting to null when it is not', () => {
    expect(
      mapProfileDetails(makeProfileDto({ garminconnect_link_method: 'personal_api_key' }))
        .garminLinkMethod,
    ).toBe('personal_api_key')
    expect(
      mapProfileDetails(makeProfileDto({ garminconnect_link_method: 'password' })).garminLinkMethod,
    ).toBe('password')
    expect(
      mapProfileDetails(makeProfileDto({ garminconnect_link_method: null })).garminLinkMethod,
    ).toBeNull()
    expect(mapProfileDetails(makeProfileDto()).garminLinkMethod).toBeNull()
  })
})

describe('mapPrivacySettings', () => {
  it('defaults a missing visibility to private, null flags to false and discoverable to on', () => {
    const privacy = mapPrivacySettings(
      makeProfileDto({
        default_activity_visibility: null,
        hide_activity_start_time: null,
        discoverable: null,
        goal_completions_shared: null,
        streak_shared: null,
      }),
    )
    expect(privacy.defaultActivityVisibility).toBe('private')
    expect(privacy.hideStartTime).toBe(false)
    expect(privacy.discoverable).toBe(true)
    expect(privacy.goalCompletionsShared).toBe(false)
    expect(privacy.streakShared).toBe(false)
  })

  it('maps an explicit discoverable opt-out', () => {
    expect(mapPrivacySettings(makeProfileDto({ discoverable: false })).discoverable).toBe(false)
  })
})

describe('profile service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('fetchProfile reads /profile and maps the response', async () => {
    vi.mocked(apiFetch).mockResolvedValue(makeProfileDto())

    const profile = await fetchProfile()

    expect(apiFetch).toHaveBeenCalledWith('/profile', { signal: undefined })
    expect(profile.username).toBe('ada')
  })

  it.each([30, null])(
    'fetchAccountLimits reads how far back activity detail and health data go (%s)',
    async (days) => {
      vi.mocked(apiFetch).mockResolvedValue({
        activity_detail_days: 7,
        health_detail_days: days,
        media_quota_bytes: null,
        media_used_bytes: 0,
        bulk_import_allowed: true,
      })

      await expect(fetchAccountLimits()).resolves.toEqual({
        activityDetailDays: 7,
        healthDetailDays: days,
      })
      expect(apiFetch).toHaveBeenCalledWith('/profile/limits', { signal: undefined })
    },
  )

  it('updateProfile PUTs the snake-cased editable fields', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(undefined)
    })
    const input: ProfileEditInput = {
      name: 'Ada L',
      city: 'Paris',
      birthdate: '1990-01-01',
      gender: 'female',
      units: 'imperial',
      weightUnits: 'metric',
      currency: 'dollar',
      height: 172,
      preferredLanguage: 'pt-PT',
      firstDayOfWeek: 'sunday',
      dateFormat: null,
      timeFormat: null,
      timezone: 'America/Los_Angeles',
    }

    await updateProfile(input, 6)

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile',
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"6"' } }),
    )
    expect(vi.mocked(apiFetch).mock.calls[0]?.[1]).not.toHaveProperty('responseType')
    expect(JSON.parse(body as string)).toEqual({
      name: 'Ada L',
      city: 'Paris',
      birthdate: '1990-01-01',
      gender: 'female',
      units: 'imperial',
      weight_units: 'metric',
      currency: 'dollar',
      height: 172,
      preferred_language: 'pt-PT',
      first_day_of_week: 'sunday',
      date_format: null,
      time_format: null,
      timezone: 'America/Los_Angeles',
    })
  })

  it('updatePrivacySettings PATCHes the snake-cased privacy fields', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(undefined)
    })
    const privacy: PrivacySettings = {
      version: 2,
      defaultActivityVisibility: 'private',
      hideStartTime: true,
      hideLocation: true,
      hideMap: false,
      hideHr: false,
      hidePower: false,
      hideCadence: false,
      hideElevation: false,
      hideSpeed: false,
      hidePace: false,
      hideLaps: false,
      hideWorkoutSetsSteps: false,
      hideGear: true,
      hidePhotos: true,
      hideCalories: true,
      discoverable: false,
      goalCompletionsShared: true,
      streakShared: true,
    }

    await updatePrivacySettings(privacy)

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/privacy',
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"2"' } }),
    )
    expect(vi.mocked(apiFetch).mock.calls[0]?.[1]).not.toHaveProperty('responseType')
    const parsed = JSON.parse(body as string) as Record<string, unknown>
    expect(parsed.default_activity_visibility).toBe('private')
    expect(parsed.hide_activity_location).toBe(true)
    expect(parsed.hide_activity_gear).toBe(true)
    expect(parsed.hide_activity_photos).toBe(true)
    expect(parsed.hide_activity_calories).toBe(true)
    expect(parsed.hide_activity_map).toBe(false)
    expect(parsed.discoverable).toBe(false)
    expect(parsed.goal_completions_shared).toBe(true)
    expect(parsed.streak_shared).toBe(true)
  })

  it('uploadProfilePhoto posts the file as multipart form data', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(undefined)
    })
    const file = new File(['x'], 'me.png', { type: 'image/png' })

    await uploadProfilePhoto(file)

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/photo',
      expect.objectContaining({ method: 'PUT', timeoutMs: 0 }),
    )
    expect(body).toBeInstanceOf(FormData)
    const uploaded = (body as FormData).get('file')
    expect(uploaded).toBeInstanceOf(File)
    expect((uploaded as File).name).toBe('me.png')
  })

  it('deleteProfilePhoto issues a DELETE to /profile/photo', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteProfilePhoto()

    expect(apiFetch).toHaveBeenCalledWith('/profile/photo', {
      method: 'DELETE',
      responseType: 'void',
    })
  })
})
