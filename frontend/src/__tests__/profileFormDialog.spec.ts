import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ProfileDetails } from '@/features/auth/types'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import ProfileFormDialog from '@/features/profile/components/ProfileFormDialog.vue'
import { userUuid } from './fixtures/activity'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
  HttpError: class extends Error {},
}))

const profile: ProfileDetails = {
  id: userUuid(1),
  version: 1,
  name: 'Tester',
  username: 'tester',
  email: 'tester@example.com',
  pendingEmail: null,
  pendingEmailExpiresAt: null,
  city: null,
  birthdate: null,
  gender: 'unspecified',
  units: 'metric',
  weightUnits: null,
  currency: 'euro',
  height: 172,
  preferredLanguage: 'en',
  firstDayOfWeek: 'monday',
  dateFormat: null,
  timeFormat: null,
  timezone: 'UTC',
  accessType: 'regular',
  hasLocalPassword: true,
  mfaEnabled: false,
  stravaLinked: false,
  stravaRevokedAt: null,
  stravaDataDeletionAt: null,
  garminLinked: false,
  garminLinkMethod: null,
  photoPath: null,
  avatarUrl: null,
  privacy: {} as ProfileDetails['privacy'],
}

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

async function mountDialog(edited: ProfileDetails = profile) {
  const wrapper = mount(ProfileFormDialog, {
    props: { open: false, profile: edited },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: {
        Dialog: passthrough,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
        RouterLink: { name: 'RouterLink', props: ['to'], template: '<a><slot /></a>' },
      },
    },
  })
  // The form seeds itself when the dialog opens.
  await wrapper.setProps({ open: true })
  return wrapper
}

async function saveBody(wrapper: Awaited<ReturnType<typeof mountDialog>>) {
  vi.mocked(apiFetch).mockClear()
  await wrapper.find('form').trigger('submit')
  // Wait for the save request itself rather than assuming it is the last call made.
  await vi.waitFor(() =>
    expect(apiFetch).toHaveBeenCalledWith('/profile', expect.objectContaining({ method: 'PATCH' })),
  )
  await flushPromises()
  const [, init] = vi.mocked(apiFetch).mock.calls.find(([, i]) => i?.method === 'PATCH')!
  return JSON.parse(String(init?.body)) as Record<string, unknown>
}

describe('ProfileFormDialog height', () => {
  const unitsSelect = (wrapper: Awaited<ReturnType<typeof mountDialog>>) =>
    wrapper
      .findAll('select')
      .find(
        (select) =>
          select.find('option[value="imperial"]').exists() &&
          !select.find('option[value="default"]').exists(),
      )!

  it('keeps a height that is not a whole number of inches when only the units change', async () => {
    // Regression: 172 cm displays as 5 ft 8 in, which converted back to 173 cm on save.
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog()

    await unitsSelect(wrapper).setValue('imperial')

    expect(await saveBody(wrapper)).toMatchObject({ units: 'imperial', height: 172 })
  })

  it('keeps the height on a later save while imperial is already selected', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog({ ...profile, units: 'imperial' })
    await wrapper.find('input[name="name"]').setValue('Renamed')

    expect(await saveBody(wrapper)).toMatchObject({ units: 'imperial', height: 172 })
  })

  it('converts the feet and inches the user edits', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog({ ...profile, units: 'imperial' })

    await wrapper.find('input[name="heightInches"]').setValue('9')

    expect(await saveBody(wrapper)).toMatchObject({ height: 175 })
  })
})

describe('ProfileFormDialog date and time formats', () => {
  type Wrapper = Awaited<ReturnType<typeof mountDialog>>
  const selectOffering = (wrapper: Wrapper, option: string) =>
    wrapper.findAll('select').find((select) => select.find(`option[value="${option}"]`).exists())!

  it('starts on automatic and sends the formats the user picks', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog()
    const date = selectOffering(wrapper, 'day_first')
    const time = selectOffering(wrapper, '24_hour')
    expect((date.element as HTMLSelectElement).value).toBe('automatic')
    expect((time.element as HTMLSelectElement).value).toBe('automatic')
    const offered = (select: typeof date) =>
      select.findAll('option').map((option) => option.text().replace(/\s/g, ' '))
    expect(offered(date)).toEqual(['Follow language', '28/12/2026', '12/28/2026', '2026-12-28'])
    expect(offered(time)).toEqual(['Follow language', '2:30 PM', '14:30'])

    await date.setValue('day_first')
    await time.setValue('24_hour')

    expect(await saveBody(wrapper)).toMatchObject({
      date_format: 'day_first',
      time_format: '24_hour',
    })
  })

  it('clears a chosen format when the user goes back to automatic', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog({ ...profile, dateFormat: 'iso', timeFormat: '12_hour' })

    await selectOffering(wrapper, 'iso').setValue('automatic')

    expect(await saveBody(wrapper)).toMatchObject({ date_format: null, time_format: '12_hour' })
  })
})

describe('ProfileFormDialog username', () => {
  it('shows the username read-only with a link to the security settings and never sends it', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog()
    await wrapper.find('input[name="name"]').setValue('Renamed')

    const username = wrapper.find('input[name="username"]')
    expect(username.exists()).toBe(true)
    expect((username.element as HTMLInputElement).value).toBe('tester')
    expect(username.attributes('disabled')).toBeDefined()
    expect(wrapper.text()).toContain(i18n.global.t('settings.profile.usernameManagedIn'))
    const link = wrapper
      .findAllComponents({ name: 'RouterLink' })
      .find((l) => l.text() === i18n.global.t('settings.profile.securitySettingsLink'))
    expect(link?.props('to')).toEqual({ name: 'settings-security' })
    expect(await saveBody(wrapper)).not.toHaveProperty('username')
  })
})

describe('ProfileFormDialog number validation', () => {
  it('rejects a metric height outside 50-272 cm and blocks saving', async () => {
    const wrapper = await mountDialog()
    const height = wrapper.find('input[name="heightCm"]')

    await height.setValue('273')
    await height.trigger('blur')

    expect(wrapper.text()).toContain(i18n.global.t('settings.users.form.heightInvalid'))
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()
  })

  it('rejects a metric height below 50 cm', async () => {
    const wrapper = await mountDialog()
    const height = wrapper.find('input[name="heightCm"]')

    await height.setValue('49')
    await height.trigger('blur')

    expect(wrapper.text()).toContain(i18n.global.t('settings.users.form.heightInvalid'))
  })

  it('accepts values on the limits', async () => {
    const wrapper = await mountDialog()

    await wrapper.find('input[name="heightCm"]').setValue('272')

    expect(wrapper.text()).not.toContain(i18n.global.t('settings.users.form.heightInvalid'))
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeUndefined()
  })
})

describe('ProfileFormDialog timezone', () => {
  const browserTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  const unsetProfile: ProfileDetails = { ...profile, timezone: null }

  it('keeps an unset timezone unset on save', async () => {
    const wrapper = await mountDialog(unsetProfile)
    await wrapper.find('input[name="name"]').setValue('Renamed')

    expect((await saveBody(wrapper)).timezone).toBeNull()
  })

  it('sets the browser timezone when the user picks the browser action', async () => {
    const wrapper = await mountDialog(unsetProfile)
    const action = wrapper
      .findAll('button[type="button"]')
      .find((button) => button.text().includes(browserTimezone))!

    await action.trigger('click')

    expect((await saveBody(wrapper)).timezone).toBe(browserTimezone)
  })
})

describe('ProfileFormDialog unchanged save', () => {
  it('sends no request and closes when nothing changed', async () => {
    const wrapper = await mountDialog()
    vi.mocked(apiFetch).mockClear()

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).not.toHaveBeenCalled()
    expect(wrapper.emitted('update:open')?.slice(-1)[0]).toEqual([false])
  })
})

describe('ProfileFormDialog refetch while open', () => {
  it('saves against the profile the form was filled from, not a newer copy', async () => {
    // Regression: the save sent the refetched version, so it overwrote the change it had not shown.
    vi.mocked(apiFetch).mockResolvedValue({ ...profile })
    const wrapper = await mountDialog({ ...profile, units: 'imperial' })
    await wrapper.setProps({
      profile: { ...profile, units: 'imperial', version: 2, height: 180, city: 'Porto' },
    })
    await wrapper.find('input[name="name"]').setValue('Renamed')

    expect(await saveBody(wrapper)).toMatchObject({ height: 172 })
    const [, init] = vi.mocked(apiFetch).mock.calls.find(([, i]) => i?.method === 'PATCH')!
    expect(new Headers(init?.headers).get('If-Match')).toBe('"1"')
  })
})
