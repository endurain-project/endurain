import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import type { ServerSettingsDto } from '@/features/serverSettings/types'

import i18n from '@/i18n'
import PhotoCropDialog from '@/components/PhotoCropDialog.vue'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import LoginPhotoCard from '@/features/serverSettings/components/LoginPhotoCard.vue'
import UnsavedChangesBar from '@/features/serverSettings/components/UnsavedChangesBar.vue'
import ServerSettingsView from '@/features/serverSettings/views/ServerSettingsView.vue'
import { queryKeys } from '@/services/queryKeys'
import { apiFetch } from '@/services/http'

vi.mock('vue-router', () => ({
  onBeforeRouteLeave: vi.fn<() => void>(),
  useRoute: () => ({ query: {} }),
  useRouter: () => ({
    push: vi.fn<() => Promise<void>>(),
    replace: vi.fn<() => Promise<void>>(),
  }),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/auth/composables/useCurrentUser', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/auth/composables/useCurrentUser')>()),
  useIsAdmin: () => ref(true),
}))
vi.mock('@/features/security/composables/useAdminStepUp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/security/composables/useAdminStepUp')>()),
  useAdminStepUp: () => ({ requirePassword: ref(true), requireMfa: ref(false) }),
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** The settings row the fake backend holds. */
let stored: ServerSettingsDto

/** Resets the fake backend to version 3 with a login photo. */
function resetStored(): void {
  stored = {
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
    password_length_regular_users: 15,
    password_length_admin_users: 15,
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
    session_absolute_timeout_hours: 720,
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
    logs_viewer_enabled: false,
    admin_console_url: null,
  }
}

/** Changes the stored settings the way every backend write does: the version goes up by one. */
function write(change: Partial<ServerSettingsDto>): ServerSettingsDto {
  stored = { ...stored, ...change, version: stored.version + 1 }
  return stored
}

/** Answers the requests of the page from the stored settings. */
async function backend(path: string, init?: RequestInit): Promise<unknown> {
  if (path === '/server-settings/login-photo') {
    const { version } = write({ login_photo_set: init?.method === 'PUT' })
    return init?.method === 'PUT' ? { version } : undefined
  }
  if (path === '/server-settings') {
    return init?.method === 'PUT' ? write({}) : stored
  }
  return []
}

let client: QueryClient
let wrapper: ReturnType<typeof mountView>

/** Mounts the page with the parts that do not matter here stubbed. */
function mountView() {
  return mount(ServerSettingsView, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: client }]],
      stubs: {
        ConfirmDialog: true,
        EmailCard: true,
        PhotoCropDialog: true,
        ServerSettingsSearch: true,
        StepUpDialog: true,
      },
    },
  })
}

/** Lets the pending requests, and the refetches they start, reach the page. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 5; turn += 1) {
    await flushPromises()
  }
}

/** The select of the default currency. */
function currency() {
  return wrapper.get<HTMLSelectElement>('[data-setting="general-currency"] select')
}

/** Uploads a cropped login photo. */
async function uploadPhoto(): Promise<void> {
  const file = new File(['x'], 'photo.png', { type: 'image/png' })
  wrapper.getComponent(LoginPhotoCard).getComponent(PhotoCropDialog).vm.$emit('confirm', file)
  await settle()
}

/** Confirms the removal of the login photo. */
async function removePhoto(): Promise<void> {
  wrapper.getComponent(LoginPhotoCard).getComponent(ConfirmDialog).vm.$emit('confirm')
  await settle()
}

/** Saves the form from the unsaved-changes bar and returns the request sent. */
async function save(): Promise<RequestInit | undefined> {
  wrapper.getComponent(UnsavedChangesBar).vm.$emit('save')
  await settle()
  return vi
    .mocked(apiFetch)
    .mock.calls.find(([path, init]) => path === '/server-settings' && init?.method === 'PUT')?.[1]
}

describe('ServerSettingsView unsaved edits', () => {
  beforeEach(async () => {
    resetStored()
    vi.mocked(apiFetch).mockReset()
    vi.mocked(apiFetch).mockImplementation(backend as typeof apiFetch)
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    wrapper = mountView()
    await settle()
    await currency().setValue('dollar')
  })

  afterEach(() => {
    wrapper.unmount()
    client.clear()
  })

  it.each([
    ['an upload', uploadPhoto, true],
    ['a removal', removePhoto, false],
  ])(
    'survive %s of the login photo and are saved on the new version',
    async (_name, act, isSet) => {
      await act()

      expect(currency().element.value).toBe('dollar')
      expect(wrapper.findComponent(UnsavedChangesBar).exists()).toBe(true)
      expect(wrapper.getComponent(LoginPhotoCard).props('loginPhotoSet')).toBe(isSet)

      const request = await save()
      expect(request?.headers).toEqual({ 'If-Match': '"4"' })
      expect(JSON.parse(String(request?.body))).toMatchObject({ currency: 'dollar' })
    },
  )

  it('survive a removal followed by an upload', async () => {
    await removePhoto()
    await uploadPhoto()

    expect(currency().element.value).toBe('dollar')
    expect((await save())?.headers).toEqual({ 'If-Match': '"5"' })
  })

  it.each([
    ['a setting', { units: 'imperial' }],
    ['an API key, which the settings do not show,', {}],
  ] as const)(
    'are dropped when %s changed besides the photo, so a save cannot overwrite it',
    async (_name, change) => {
      write(change)
      await uploadPhoto()

      expect(currency().element.value).toBe('euro')
      expect(wrapper.findComponent(UnsavedChangesBar).exists()).toBe(false)
    },
  )

  it('are dropped when a refetch brings a change of another administrator', async () => {
    await uploadPhoto()
    write({ units: 'imperial' })
    await client.invalidateQueries({ queryKey: queryKeys.serverSettings.detail() })
    await settle()

    expect(currency().element.value).toBe('euro')
  })

  it('leave a clean form once an API key was replaced', async () => {
    await uploadPhoto()
    await wrapper.get('[data-setting="maps-api-key"] input').setValue('new-key')
    await save()

    expect(wrapper.findComponent(UnsavedChangesBar).exists()).toBe(false)
  })
})
