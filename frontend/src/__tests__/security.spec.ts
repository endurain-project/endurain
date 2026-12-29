import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { SecuritySessionDto } from '@/features/security/types'

import { apiFetch } from '@/services/http'
import {
  cancelEmailChange,
  changeEmail,
  changePassword,
  changeUsername,
  deleteAccount,
  disableMfa,
  enableMfa,
  fetchBackupCodeStatus,
  fetchMfaStatus,
  fetchSessions,
  mapBackupCodeStatus,
  mapBackupCodes,
  mapMfaSetup,
  mapMfaStatus,
  mapKnownDevice,
  mapSecuritySession,
  regenerateBackupCodes,
  resendEmailChange,
  revokeOtherSessions,
  revokeSession,
  fetchKnownDevices,
  forgetAllKnownDevices,
  forgetKnownDevice,
  forgetOtherKnownDevices,
  signOutEverywhere,
  setupMfa,
} from '@/features/security/services/security'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const sessionDto: SecuritySessionDto = {
  id: '00000000-0000-4000-8000-0000000000e1',
  user_id: '00000000-0000-4000-8000-000000000005',
  ip_address: '1.2.3.4',
  device_type: 'desktop',
  operating_system: 'macOS',
  operating_system_version: '14',
  browser: 'Firefox',
  browser_version: '120',
  created_at: '2026-01-01T00:00:00Z',
  last_activity_at: '2026-01-02T00:00:00Z',
  expires_at: '2026-02-01T00:00:00Z',
  is_current: true,
}

const mappedSession = {
  id: '00000000-0000-4000-8000-0000000000e1',
  ipAddress: '1.2.3.4',
  deviceType: 'desktop',
  operatingSystem: 'macOS',
  operatingSystemVersion: '14',
  browser: 'Firefox',
  browserVersion: '120',
  createdAt: '2026-01-01T00:00:00Z',
  lastActivityAt: '2026-01-02T00:00:00Z',
  expiresAt: '2026-02-01T00:00:00Z',
  app: { appId: null, appName: null },
  appRedirectUri: null,
  isCurrent: true,
}

describe('security mappers', () => {
  it('maps MFA status', () => {
    expect(mapMfaStatus({ mfa_enabled: true })).toEqual({ enabled: true })
  })

  it('maps MFA setup (drops the app name)', () => {
    expect(
      mapMfaSetup({ secret: 'SEC', qr_code: 'data:image/png;base64,AAA', app_name: 'Endurain' }),
    ).toEqual({ secret: 'SEC', qrCode: 'data:image/png;base64,AAA' })
  })

  it('maps backup-code status', () => {
    expect(
      mapBackupCodeStatus({ has_codes: true, total: 10, unused: 8, used: 2, created_at: null }),
    ).toEqual({ hasCodes: true, total: 10, unused: 8, used: 2 })
  })

  it('maps regenerated backup codes', () => {
    expect(mapBackupCodes({ codes: ['x', 'y'], created_at: '2026-01-01' })).toEqual({
      codes: ['x', 'y'],
      createdAt: '2026-01-01',
    })
  })

  it('maps a session DTO to the clean model', () => {
    expect(mapSecuritySession(sessionDto)).toEqual(mappedSession)
  })

  it('maps the app a session was signed in through', () => {
    expect(
      mapSecuritySession({ ...sessionDto, app_redirect_uri: 'com.example.app:/callback' })
        .appRedirectUri,
    ).toBe('com.example.app:/callback')
  })
})

describe('security service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('changePassword PUTs the snake-cased step-up body', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await changePassword({
      currentPassword: 'old',
      newPassword: 'new',
      mfaCode: '123456',
      revokeOtherSessions: true,
    })

    expect(apiFetch).toHaveBeenCalledWith('/profile/password/change', {
      method: 'POST',
      body: JSON.stringify({
        password: 'new',
        revoke_other_sessions: true,
        step_up: { current_password: 'old', mfa_code: '123456' },
      }),
      responseType: 'void',
    })
  })

  it('fetchMfaStatus reads the status path and maps it', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ mfa_enabled: false })

    expect(await fetchMfaStatus()).toEqual({ enabled: false })
    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/mfa/status',
      expect.objectContaining({ signal: undefined }),
    )
  })

  it('setupMfa POSTs to the setup path and maps the response', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      secret: 'SEC',
      qr_code: 'data:image/png;base64,AAA',
      app_name: 'Endurain',
    })

    expect(await setupMfa()).toEqual({ secret: 'SEC', qrCode: 'data:image/png;base64,AAA' })
    expect(apiFetch).toHaveBeenCalledWith('/profile/mfa/setup', { method: 'POST' })
  })

  it('enableMfa POSTs the code and returns the backup codes', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ codes: ['a', 'b'], created_at: '2026-01-01T00:00:00Z' })

    const codes = await enableMfa({
      mfaCode: '123456',
      currentPassword: 'pw',
      revokeOtherSessions: true,
    })

    expect(apiFetch).toHaveBeenCalledWith('/profile/mfa/enable', {
      method: 'POST',
      body: JSON.stringify({
        totp_code: '123456',
        step_up: { current_password: 'pw', mfa_code: null },
        revoke_other_sessions: true,
      }),
    })
    expect(codes).toEqual(['a', 'b'])
  })

  it('enableMfa sends false when the user keeps their other sessions', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ codes: [], created_at: '2026-01-01T00:00:00Z' })

    await enableMfa({ mfaCode: '123456', currentPassword: 'pw', revokeOtherSessions: false })

    const body = JSON.parse(String(vi.mocked(apiFetch).mock.calls[0]![1]?.body))
    expect(body.revoke_other_sessions).toBe(false)
  })

  it('disableMfa POSTs the step-up body', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await disableMfa({ currentPassword: 'pw', mfaCode: '123456' }, true)

    expect(apiFetch).toHaveBeenCalledWith('/profile/mfa/disable', {
      method: 'POST',
      body: JSON.stringify({
        step_up: { current_password: 'pw', mfa_code: '123456' },
        revoke_other_sessions: true,
      }),
      responseType: 'void',
    })
  })

  it('disableMfa sends false when the user keeps their other sessions', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await disableMfa({ currentPassword: 'pw', mfaCode: '123456' }, false)

    const body = JSON.parse(String(vi.mocked(apiFetch).mock.calls[0]![1]?.body))
    expect(body.revoke_other_sessions).toBe(false)
  })

  it('fetchBackupCodeStatus maps the counts', async () => {
    vi.mocked(apiFetch).mockResolvedValue({
      has_codes: true,
      total: 10,
      unused: 9,
      used: 1,
      created_at: null,
    })

    expect(await fetchBackupCodeStatus()).toEqual({
      hasCodes: true,
      total: 10,
      unused: 9,
      used: 1,
    })
  })

  it('regenerateBackupCodes POSTs the step-up body and maps the result', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ codes: ['x'], created_at: '2026-01-01' })

    const result = await regenerateBackupCodes({ currentPassword: 'pw', mfaCode: '123456' }, true)

    expect(apiFetch).toHaveBeenCalledWith('/profile/mfa/backup-codes', {
      method: 'POST',
      body: JSON.stringify({
        step_up: { current_password: 'pw', mfa_code: '123456' },
        revoke_other_sessions: true,
      }),
    })
    expect(result).toEqual({ codes: ['x'], createdAt: '2026-01-01' })
  })

  it('regenerateBackupCodes sends false when the user keeps their other sessions', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ codes: [], created_at: '2026-01-01' })

    await regenerateBackupCodes({ currentPassword: 'pw', mfaCode: '123456' }, false)

    const body = JSON.parse(String(vi.mocked(apiFetch).mock.calls[0]![1]?.body))
    expect(body.revoke_other_sessions).toBe(false)
  })

  it('fetchSessions reads the sessions path and maps the records', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({ items: [sessionDto], next: 2 })
      .mockResolvedValueOnce({ items: [sessionDto], next: null })

    expect(await fetchSessions()).toEqual([mappedSession, mappedSession])
    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      '/profile/sessions?num_records=200&page_number=1',
      expect.objectContaining({ signal: undefined }),
    )
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      '/profile/sessions?num_records=200&page_number=2',
      expect.objectContaining({ signal: undefined }),
    )
  })

  it('fetchSessions maps a null payload to an empty array', async () => {
    vi.mocked(apiFetch).mockResolvedValue(null)
    await expect(fetchSessions()).resolves.toEqual([])
  })

  it('revokeSession DELETEs the session path', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await revokeSession('00000000-0000-4000-8000-0000000000e1')

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/sessions/00000000-0000-4000-8000-0000000000e1',
      {
        method: 'DELETE',
        responseType: 'void',
      },
    )
  })

  it('revokeOtherSessions POSTs the revoke action keeping the current session', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await revokeOtherSessions()

    expect(apiFetch).toHaveBeenCalledWith('/profile/sessions/revoke?keep_current=true', {
      method: 'POST',
      responseType: 'void',
    })
  })
})

describe('signOutEverywhere', () => {
  it('POSTs the revoke action of the sessions collection', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await signOutEverywhere()

    expect(apiFetch).toHaveBeenCalledWith('/profile/sessions/revoke', {
      method: 'POST',
      responseType: 'void',
    })
  })
})

describe('deleteAccount', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('POSTs the step-up body to the delete-account path', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteAccount({ currentPassword: 'pw', mfaCode: '123456' })

    expect(apiFetch).toHaveBeenCalledWith('/profile/delete-account', {
      method: 'POST',
      body: JSON.stringify({ step_up: { current_password: 'pw', mfa_code: '123456' } }),
      responseType: 'void',
    })
  })

  it('sends null for step-up fields that do not apply', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteAccount({ currentPassword: null, mfaCode: null })

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/delete-account',
      expect.objectContaining({
        body: JSON.stringify({ step_up: { current_password: null, mfa_code: null } }),
      }),
    )
  })
})

describe('identity-provider re-authentication', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('sends the ticket and verifier as idp_reauth', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteAccount({
      currentPassword: null,
      mfaCode: null,
      idpReauth: { ticket: 't', codeVerifier: 'v' },
    })

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/delete-account',
      expect.objectContaining({
        body: JSON.stringify({
          step_up: {
            current_password: null,
            mfa_code: null,
            idp_reauth: { ticket: 't', code_verifier: 'v' },
          },
        }),
      }),
    )
  })
})

describe('changeEmail', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('POSTs the new address together with the step-up credentials', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ pending_email: 'new@example.com' })

    const pending = await changeEmail(
      'new@example.com',
      { currentPassword: 'pw', mfaCode: '123456' },
      true,
    )

    expect(apiFetch).toHaveBeenCalledWith('/profile/email/change', {
      method: 'POST',
      body: JSON.stringify({
        email: 'new@example.com',
        revoke_other_sessions: true,
        step_up: { current_password: 'pw', mfa_code: '123456' },
      }),
    })
    expect(pending).toBe(true)
  })

  it('reports an address the server applied at once as not pending', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ email: 'new@example.com', pending_email: null })

    await expect(
      changeEmail('new@example.com', { currentPassword: 'pw', mfaCode: null }, false),
    ).resolves.toBe(false)
  })
})

describe('changeUsername', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('POSTs the new username together with the step-up credentials', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await changeUsername('new_name', { currentPassword: 'pw', mfaCode: '123456' }, false)

    expect(apiFetch).toHaveBeenCalledWith('/profile/username/change', {
      method: 'POST',
      body: JSON.stringify({
        username: 'new_name',
        revoke_other_sessions: false,
        step_up: { current_password: 'pw', mfa_code: '123456' },
      }),
      responseType: 'void',
    })
  })
})

describe('pending email change', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('POSTs the resend endpoint', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await resendEmailChange()

    expect(apiFetch).toHaveBeenCalledWith('/profile/email/change/resend', {
      method: 'POST',
      responseType: 'void',
    })
  })

  it('DELETEs the pending change', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await cancelEmailChange()

    expect(apiFetch).toHaveBeenCalledWith('/profile/email/change', {
      method: 'DELETE',
      responseType: 'void',
    })
  })
})

describe('known devices', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('maps a known device, collapsing missing descriptions to null', () => {
    expect(
      mapKnownDevice({
        id: '00000000-0000-4000-8000-000000000004',
        created_at: '2026-01-01T00:00:00Z',
        last_seen_at: '2026-01-02T00:00:00Z',
        is_current: false,
      }),
    ).toEqual({
      id: '00000000-0000-4000-8000-000000000004',
      browser: null,
      operatingSystem: null,
      deviceType: null,
      createdAt: '2026-01-01T00:00:00Z',
      lastSeenAt: '2026-01-02T00:00:00Z',
      isCurrent: false,
    })
  })

  it('fetchKnownDevices reads every page of /profile/devices', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [
        {
          id: '00000000-0000-4000-8000-000000000004',
          browser: 'Firefox',
          operating_system: 'Linux',
          device_type: 'PC',
          created_at: '2026-01-01T00:00:00Z',
          last_seen_at: '2026-01-02T00:00:00Z',
          is_current: true,
        },
      ],
      next: null,
    })

    const devices = await fetchKnownDevices()

    expect(String(vi.mocked(apiFetch).mock.calls[0]?.[0])).toContain('/profile/devices')
    expect(devices).toEqual([
      expect.objectContaining({
        id: '00000000-0000-4000-8000-000000000004',
        browser: 'Firefox',
        isCurrent: true,
      }),
    ])
  })

  it('forgetKnownDevice POSTs the step-up body to the delete route', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await forgetKnownDevice('00000000-0000-4000-8000-000000000004', {
      currentPassword: 'pw',
      mfaCode: null,
    })

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/devices/00000000-0000-4000-8000-000000000004/delete',
      {
        method: 'POST',
        body: JSON.stringify({ step_up: { current_password: 'pw', mfa_code: null } }),
        responseType: 'void',
      },
    )
  })

  it('forgetOtherKnownDevices POSTs the step-up body to the delete-others route', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await forgetOtherKnownDevices({ currentPassword: 'pw', mfaCode: null })

    expect(apiFetch).toHaveBeenCalledWith('/profile/devices/delete-others', {
      method: 'POST',
      body: JSON.stringify({ step_up: { current_password: 'pw', mfa_code: null } }),
      responseType: 'void',
    })
  })

  it('forgetAllKnownDevices POSTs the step-up body to the delete-all route', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await forgetAllKnownDevices({ currentPassword: 'pw', mfaCode: null })

    expect(apiFetch).toHaveBeenCalledWith('/profile/devices/delete-all', {
      method: 'POST',
      body: JSON.stringify({ step_up: { current_password: 'pw', mfa_code: null } }),
      responseType: 'void',
    })
  })
})
