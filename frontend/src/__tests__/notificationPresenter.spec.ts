import { describe, expect, it } from 'vitest'
import {
  Activity,
  Bell,
  FolderInput,
  KeyRound,
  LockKeyhole,
  LogIn,
  MessageCircle,
  RefreshCw,
  ShieldAlert,
  ThumbsUp,
  UserCheck,
  UserPlus,
  Unplug,
  Watch,
} from '@lucide/vue'

import i18n from '@/i18n'
import type {
  Notification,
  NotificationOptionsOf,
  NotificationType,
} from '@/features/notifications/types'

import {
  presentNotification,
  type NotificationPresenterContext,
} from '@/features/notifications/utils/notificationPresenter'
import { activityUuid, userUuid } from './fixtures/activity'

/** Stands in for the viewer's date format and shows the zone it was asked for. */
const formatDate = (date: string, timeZone: string) => `${date} in ${timeZone}`

/**
 * Builds a notification with sensible defaults so each test only states the
 * fields it cares about. The caller states the options of the type it names.
 *
 * @param type - The notification type.
 * @param options - The options that type stores.
 * @returns A notification model for the presenter.
 */
function make<Type extends NotificationType>(
  type: Type,
  options: NotificationOptionsOf<Type>,
): Notification {
  return {
    id: '00000000-0000-4000-8000-000000000001',
    type,
    read: false,
    options,
    createdAt: '2026-06-19T10:00:00Z',
    userId: userUuid(5),
  } as Notification
}

const USER = { user_id: userUuid(3), user_name: 'Ada', user_username: 'ada' }
const NO_OPTIONS = {}

/** Presents a notification with {@link formatDate} and whatever other context a test states. */
function present(
  notification: Notification,
  context: Omit<NotificationPresenterContext, 'formatDate'> = {},
) {
  return presentNotification(notification, { formatDate, ...context })
}

describe('presentNotification', () => {
  it('presents a new-activity notification with a deep link', () => {
    const result = present(make('new_activity', { activity_id: activityUuid(42) }))

    expect(result.icon).toBe(Activity)
    expect(result.titleKey).toBe('notifications.types.newActivity.title')
    expect(result.bodyKey).toBe('notifications.types.newActivity.body')
    expect(result.to).toEqual({ name: 'activity', params: { id: activityUuid(42) } })
  })

  it('links a follower request to the viewer followers list', () => {
    const result = present(make('new_follower_request', USER), {
      currentUserId: userUuid(9),
    })

    expect(result.icon).toBe(UserPlus)
    expect(result.bodyParams).toEqual({ name: 'Ada', username: 'ada' })
    expect(result.to).toEqual({
      name: 'user',
      params: { id: userUuid(9) },
      query: { tab: 'followers' },
    })
  })

  it('omits the follower-request link without a current user id', () => {
    expect(present(make('new_follower_request', USER)).to).toBeNull()
  })

  it('links an accepted follower request to that user', () => {
    const result = present(make('new_follower_request_accepted', USER))

    expect(result.icon).toBe(UserCheck)
    expect(result.to).toEqual({ name: 'user', params: { id: userUuid(3) } })
  })

  it('links a like notification to the activity', () => {
    const result = present(make('activity_like', { ...USER, activity_id: activityUuid(42) }))

    expect(result.icon).toBe(ThumbsUp)
    expect(result.titleKey).toBe('notifications.types.activityLike.title')
    expect(result.bodyKey).toBe('notifications.types.activityLike.body')
    expect(result.bodyParams).toEqual({ name: 'Ada', username: 'ada' })
    expect(result.to).toEqual({ name: 'activity', params: { id: activityUuid(42) } })
  })

  it('links a comment notification to the comments of the activity', () => {
    const result = present(make('activity_comment', { ...USER, activity_id: activityUuid(42) }))

    expect(result.icon).toBe(MessageCircle)
    expect(result.titleKey).toBe('notifications.types.activityComment.title')
    expect(result.bodyKey).toBe('notifications.types.activityComment.body')
    expect(result.bodyParams).toEqual({ name: 'Ada', username: 'ada' })
    expect(result.to).toEqual({
      name: 'activity',
      params: { id: activityUuid(42) },
      hash: '#comments',
    })
  })

  it('routes a Garmin token expiry to settings integrations', () => {
    const result = present(make('garmin_token_expired', NO_OPTIONS))

    expect(result.icon).toBe(Watch)
    expect(result.to).toEqual({ name: 'settings', query: { tab: 'integrations' } })
  })

  it('tells the user a Garmin personal API key expired when it was linked with one', () => {
    const result = present(make('garmin_token_expired', { method: 'personal_api_key' }))

    expect(result.titleKey).toBe('notifications.types.garminTokenExpired.title')
    expect(result.bodyKey).toBe('notifications.types.garminTokenExpired.bodyApiKey')
  })

  it.each([null, 'password'] as const)(
    'keeps the session-expired text for a Garmin link made with method %s',
    (method) => {
      const result = present(make('garmin_token_expired', { method }))

      expect(result.bodyKey).toBe('notifications.types.garminTokenExpired.body')
    },
  )

  it('routes a Strava token expiry to settings integrations', () => {
    const result = present(make('strava_token_expired', NO_OPTIONS))

    expect(result.icon).toBe(Unplug)
    expect(result.titleKey).toBe('notifications.types.stravaTokenExpired.title')
    expect(result.to).toEqual({ name: 'settings', query: { tab: 'integrations' } })
  })

  it('presents a finished bulk import with what happened to its files', () => {
    const result = present(
      make('bulk_import_finished', {
        import_source: 'garmin',
        outcome: 'succeeded',
        error_code: null,
        files_imported: 12,
        files_skipped: 3,
        files_failed: 0,
      }),
    )

    expect(result.icon).toBe(FolderInput)
    expect(result.to).toEqual({ name: 'settings-import' })
    expect(i18n.global.t(result.titleKey)).toBe('Import finished')
    expect(i18n.global.t(result.bodyKey, result.bodyParams ?? {})).toBe(
      'Files imported: 12. Already present: 3. Failed: 0.',
    )
  })

  it('says that an import of health history alone had no activities', () => {
    const result = present(
      make('bulk_import_finished', {
        import_source: 'garmin',
        outcome: 'succeeded',
        error_code: null,
        files_imported: 0,
        files_skipped: 0,
        files_failed: 0,
      }),
    )

    expect(i18n.global.t(result.titleKey)).toBe('Import finished')
    expect(i18n.global.t(result.bodyKey)).toBe('Import finished. It had no activities.')
  })

  it.each([
    ['generic', 'no_activities_found', 'The import failed: no activities were found.'],
    [
      'garmin',
      'missing_manifest',
      'The import failed: the export has no summarizedActivities.json and no health files.',
    ],
    ['strava', 'missing_manifest', 'The import failed: the export has no activities.csv.'],
    ['generic', 'a_code_of_a_newer_server', 'The import could not be completed.'],
    ['generic', null, 'The import could not be completed.'],
  ] as const)('says why a %s import failed with %s', (import_source, error_code, text) => {
    const result = present(
      make('bulk_import_finished', {
        import_source,
        outcome: 'failed',
        error_code,
        files_imported: 0,
        files_skipped: 0,
        files_failed: 0,
      }),
      { hasMessage: (key) => i18n.global.te(key) },
    )

    expect(result.icon).toBe(FolderInput)
    expect(i18n.global.t(result.titleKey)).toBe('Import failed')
    expect(i18n.global.t(result.bodyKey)).toBe(text)
  })

  it.each([
    ['garmin', 'activities', 'succeeded', Watch, 'activitiesSucceeded', 'Garmin Connect'],
    ['garmin', 'activities', 'failed', Watch, 'activitiesFailed', 'Garmin Connect'],
    ['garmin', 'health', 'succeeded', Watch, 'healthSucceeded', 'Garmin Connect'],
    ['garmin', 'health', 'failed', Watch, 'healthFailed', 'Garmin Connect'],
    ['strava', 'activities', 'succeeded', RefreshCw, 'activitiesSucceeded', 'Strava'],
    ['strava', 'activities', 'failed', RefreshCw, 'activitiesFailed', 'Strava'],
  ] as const)(
    'presents a finished %s %s sync that %s',
    (provider, data, outcome, icon, key, providerName) => {
      const result = present(
        make('provider_sync_finished', {
          provider,
          data,
          outcome,
          start_date: '2024-01-01',
          end_date: '2024-03-31',
          error_code: null,
        }),
      )

      expect(result.icon).toBe(icon)
      expect(result.titleKey).toBe(`notifications.types.providerSyncFinished.${key}.title`)
      expect(result.bodyKey).toBe(`notifications.types.providerSyncFinished.${key}.body`)
      expect(result.bodyParams).toEqual({
        provider: providerName,
        start: '2024-01-01 in UTC',
        end: '2024-03-31 in UTC',
      })
      expect(result.to).toEqual({ name: 'settings', query: { tab: 'integrations' } })
      expect(i18n.global.t(result.bodyKey, result.bodyParams ?? {})).not.toBe(result.bodyKey)
    },
  )

  it('names the day the Strava data is deleted when access was revoked on Strava', () => {
    const result = present(make('strava_token_expired', { delete_on: '2026-11-12' }))

    expect(result.titleKey).toBe('notifications.types.stravaTokenExpired.title')
    expect(result.bodyKey).toBe('notifications.types.stravaTokenExpired.bodyRevoked')
    expect(result.bodyParams).toEqual({ date: '2026-11-12 in UTC' })
    expect(result.to).toEqual({ name: 'settings', query: { tab: 'integrations' } })
  })

  it('keeps the plain Strava message when no deletion day is named', () => {
    const result = present(make('strava_token_expired', NO_OPTIONS))

    expect(result.bodyKey).toBe('notifications.types.stravaTokenExpired.body')
    expect(result.bodyParams).toBeUndefined()
  })

  it('tells the user their Strava data was deleted', () => {
    const result = present(make('strava_data_deleted', NO_OPTIONS))

    expect(result.titleKey).toBe('notifications.types.stravaDataDeleted.title')
    expect(result.bodyKey).toBe('notifications.types.stravaDataDeleted.body')
    expect(result.to).toEqual({ name: 'settings', query: { tab: 'integrations' } })
  })

  it('names the linked provider and routes to security settings', () => {
    const result = present(
      make('idp_linked', { idp_id: '00000000-0000-4000-8000-000000000004', idp_name: 'Authentik' }),
    )

    expect(result.icon).toBe(KeyRound)
    expect(result.titleKey).toBe('notifications.types.idpLinked.title')
    expect(result.bodyKey).toBe('notifications.types.idpLinked.body')
    expect(result.bodyParams).toEqual({ name: 'Authentik' })
    expect(result.to).toEqual({ name: 'settings-security' })
  })

  it('falls back to the generic body when the linked provider has no name', () => {
    const result = present(
      make('idp_linked', { idp_id: '00000000-0000-4000-8000-000000000004', idp_name: null }),
    )

    expect(result.bodyKey).toBe('notifications.types.idpLinked.bodyGeneric')
  })

  it.each([
    ['password_changed', 'passwordChanged'],
    ['password_reset', 'passwordReset'],
    ['password_set_by_admin', 'passwordSetByAdmin'],
    ['mfa_enabled', 'mfaEnabled'],
    ['mfa_disabled', 'mfaDisabled'],
    ['mfa_reset_by_admin', 'mfaResetByAdmin'],
    ['password_change_required_by_admin', 'passwordChangeRequiredByAdmin'],
    ['backup_codes_generated', 'backupCodesGenerated'],
    ['api_key_created', 'apiKeyCreated'],
    ['api_keys_revoked_by_admin', 'apiKeysRevokedByAdmin'],
    ['account_locked', 'accountLocked'],
    ['mfa_locked', 'mfaLocked'],
    ['step_up_session_ended', 'stepUpSessionEnded'],
    ['step_up_locked', 'stepUpLocked'],
    ['refresh_token_reuse_detected', 'refreshTokenReuseDetected'],
    ['account_deactivated_by_admin', 'accountDeactivatedByAdmin'],
    ['username_changed', 'usernameChanged'],
  ])('presents the %s account-security change', (change, key) => {
    const result = present(make('account_security_changed', { change }))

    expect(result.icon).toBe(LockKeyhole)
    expect(result.titleKey).toBe(`notifications.types.accountSecurityChanged.${key}.title`)
    expect(result.bodyKey).toBe(`notifications.types.accountSecurityChanged.${key}.body`)
    expect(result.to).toEqual({ name: 'settings-security' })
  })

  it.each(['passwordReset', 'passwordSetByAdmin'])(
    'tells the user that the %s recovery ended their API keys and pending email change',
    (key) => {
      const body = i18n.global.t(`notifications.types.accountSecurityChanged.${key}.body`)

      expect(body).toContain('API keys')
      expect(body).toContain('pending email change')
    },
  )

  it('names the provider of an unlink', () => {
    const result = present(
      make('account_security_changed', {
        change: 'identity_provider_unlinked',
        idp_id: '00000000-0000-4000-8000-000000000004',
        idp_name: 'Authentik',
      }),
    )

    expect(result.titleKey).toBe(
      'notifications.types.accountSecurityChanged.identityProviderUnlinked.title',
    )
    expect(result.bodyKey).toBe(
      'notifications.types.accountSecurityChanged.identityProviderUnlinked.body',
    )
    expect(result.bodyParams).toEqual({ name: 'Authentik' })
  })

  it('falls back to the generic unlink body when the provider has no name', () => {
    const result = present(
      make('account_security_changed', {
        change: 'identity_provider_unlinked',
        idp_id: '00000000-0000-4000-8000-000000000004',
        idp_name: null,
      }),
    )

    expect(result.bodyKey).toBe(
      'notifications.types.accountSecurityChanged.identityProviderUnlinked.bodyGeneric',
    )
  })

  it.each([
    [3, 'bodyRemaining', { name: '', count: '3' }],
    [0, 'bodyNone', { name: '', count: '0' }],
  ])(
    'tells the user how many backup codes are left when %s remain',
    (remaining, bodyKey, params) => {
      const result = present(
        make('account_security_changed', {
          change: 'backup_code_used',
          backup_codes_remaining: remaining,
        }),
      )

      expect(result.icon).toBe(LockKeyhole)
      expect(result.titleKey).toBe(
        'notifications.types.accountSecurityChanged.backupCodeUsed.title',
      )
      expect(result.bodyKey).toBe(
        `notifications.types.accountSecurityChanged.backupCodeUsed.${bodyKey}`,
      )
      expect(result.bodyParams).toEqual(params)
      expect(result.to).toEqual({ name: 'settings-security' })
    },
  )

  it('falls back to the plain backup-code body when the count is unknown', () => {
    const result = present(make('account_security_changed', { change: 'backup_code_used' }))

    expect(result.bodyKey).toBe('notifications.types.accountSecurityChanged.backupCodeUsed.body')
  })

  it.each([
    ['admin', 'bodyAdmin'],
    ['regular', 'bodyRegular'],
    [null, 'body'],
  ])('names the new access %s of a role change', (accessType, bodyKey) => {
    const result = present(
      make('account_security_changed', {
        change: 'role_changed_by_admin',
        access_type: accessType,
      }),
    )

    expect(result.titleKey).toBe(
      'notifications.types.accountSecurityChanged.roleChangedByAdmin.title',
    )
    expect(result.bodyKey).toBe(
      `notifications.types.accountSecurityChanged.roleChangedByAdmin.${bodyKey}`,
    )
  })

  it.each([
    ['password_reset', 'passwordReset', true, 'bodyLinksRemoved'],
    ['password_reset', 'passwordReset', undefined, 'body'],
    ['password_set_by_admin', 'passwordSetByAdmin', true, 'bodyLinksRemoved'],
    ['password_set_by_admin', 'passwordSetByAdmin', undefined, 'body'],
  ])('says for %s whether provider links were removed', (change, key, removed, bodyKey) => {
    const result = present(
      make('account_security_changed', { change, identity_links_removed: removed }),
    )

    const expected = `notifications.types.accountSecurityChanged.${key}.${bodyKey}`
    expect(result.bodyKey).toBe(expected)
    expect(i18n.global.te(expected)).toBe(true)
  })

  it('degrades to a generic security message for an unknown change', () => {
    const result = present(make('account_security_changed', { change: 'something_new' }))

    expect(result.icon).toBe(LockKeyhole)
    expect(result.titleKey).toBe('notifications.types.accountSecurityChanged.unknown.title')
    expect(result.bodyKey).toBe('notifications.types.accountSecurityChanged.unknown.body')
    expect(result.to).toEqual({ name: 'settings-security' })
  })

  it('presents a sign-in from a new device with its browser and system', () => {
    const result = present(
      make('new_device_sign_in', {
        browser: 'Firefox',
        operating_system: 'Linux',
        ip_address: '203.0.113.7',
      }),
    )

    expect(result.icon).toBe(LogIn)
    expect(result.titleKey).toBe('notifications.types.newDeviceSignIn.title')
    expect(result.bodyKey).toBe('notifications.types.newDeviceSignIn.body')
    expect(result.bodyParams).toEqual({ browser: 'Firefox', os: 'Linux', ip: '203.0.113.7' })
    expect(result.to).toEqual({ name: 'settings-security' })
  })

  it('routes an admin sign-up approval to the pending user', () => {
    const result = present(
      make('admin_new_sign_up_approval_request', {
        user_id: userUuid(7),
        user_name: 'Ada',
        user_username: 'ada',
      }),
    )

    expect(result.icon).toBe(ShieldAlert)
    expect(result.bodyParams).toEqual({ name: 'Ada', username: 'ada' })
    expect(result.to).toEqual({ name: 'settings-user-detail', params: { id: userUuid(7) } })
  })

  it('tells an admin which user was promoted and links to them', () => {
    const result = present(
      make('admin_user_promoted', { user_id: userUuid(7), user_name: 'Ada', user_username: 'ada' }),
    )

    expect(result.icon).toBe(ShieldAlert)
    expect(result.titleKey).toBe('notifications.types.adminUserPromoted.title')
    expect(result.bodyKey).toBe('notifications.types.adminUserPromoted.body')
    expect(result.bodyParams).toEqual({ name: 'Ada', username: 'ada' })
    expect(result.to).toEqual({ name: 'settings-user-detail', params: { id: userUuid(7) } })
  })

  it('presents the retired duplicate-activity type, which a server no longer sends, as an unknown one', () => {
    const result = present(
      make('duplicate_activity' as NotificationType, { activity_id: activityUuid(7) }),
    )

    expect(result.icon).toBe(Bell)
    expect(result.titleKey).toBe('notifications.types.unknown.title')
    expect(result.to).toBeNull()
  })

  it('falls back to a neutral bell for unknown types', () => {
    const result = present(make('bogus' as NotificationType, NO_OPTIONS))

    expect(result.icon).toBe(Bell)
    expect(result.titleKey).toBe('notifications.types.unknown.title')
    expect(result.to).toBeNull()
  })
})
