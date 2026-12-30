import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { type Component, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import i18n from '@/i18n'
import { Button } from '@/components/ui/button'
import { ErrorState } from '@/components/ui/error-state'
import { PageHeader } from '@/components/ui/page-header'
import UserActivityCommentsList from '@/features/activitySocial/components/UserActivityCommentsList.vue'
import BlockedUsersCard from '@/features/followers/components/BlockedUsersCard.vue'
import GearsSettingsView from '@/features/gears/views/GearsSettingsView.vue'
import IdentityProvidersSettingsView from '@/features/identityProviders/views/IdentityProvidersSettingsView.vue'
import BulkImportHistory from '@/features/import/components/BulkImportHistory.vue'
import ImportSettingsView from '@/features/import/views/ImportSettingsView.vue'
import IntegrationsSettingsView from '@/features/integrations/views/IntegrationsSettingsView.vue'
import DefaultGearCard from '@/features/profile/components/DefaultGearCard.vue'
import ProfileSettingsView from '@/features/profile/views/ProfileSettingsView.vue'
import ApiKeysCard from '@/features/security/components/ApiKeysCard.vue'
import KnownDevicesCard from '@/features/security/components/KnownDevicesCard.vue'
import LinkedAccountsCard from '@/features/security/components/LinkedAccountsCard.vue'
import MfaCard from '@/features/security/components/MfaCard.vue'
import SessionsCard from '@/features/security/components/SessionsCard.vue'
import SecuritySettingsView from '@/features/security/views/SecuritySettingsView.vue'
import EmailCard from '@/features/serverSettings/components/EmailCard.vue'
import LogsTab from '@/features/serverSettings/components/tabs/LogsTab.vue'
import ServerSettingsView from '@/features/serverSettings/views/ServerSettingsView.vue'
import SettingsView from '@/features/settings/views/SettingsView.vue'
import UserApiKeysList from '@/features/users/components/UserApiKeysList.vue'
import UserIdentityProvidersList from '@/features/users/components/UserIdentityProvidersList.vue'
import UserSessionsList from '@/features/users/components/UserSessionsList.vue'
import UserDetailView from '@/features/users/views/UserDetailView.vue'
import UsersSettingsView from '@/features/users/views/UsersSettingsView.vue'
import { apiFetch } from '@/services/http'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

vi.mock('@/features/auth/composables/useCurrentUser', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/auth/composables/useCurrentUser')>()),
  useIsAdmin: () => ref(true),
}))

const USER_ID = '00000000-0000-4000-8000-000000000007'

enableAutoUnmount(afterEach)

/** Mounts a settings page or section on the user detail route, which the pages that need no user ignore. */
async function mountPart(component: Component, props: Record<string, unknown> = {}) {
  const page = { template: '<div />' }
  const names = ['settings-users', 'settings-security', 'settings-profile', 'activity', 'user']
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/settings/users/:id', name: 'settings-user-detail', component: page },
      ...names.map((name) => ({ path: `/${name}/:id?`, name, component: page })),
      { path: '/:path(.*)*', component: page },
    ],
  })
  await router.push(`/settings/users/${USER_ID}`)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(component, {
    props,
    global: {
      plugins: [i18n, authedPinia(), router, [VueQueryPlugin, { queryClient }]],
      stubs: { StepUpDialog: true, SettingsNav: true },
    },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

describe('settings pages', () => {
  const pages = {
    'settings.profile.title': ProfileSettingsView,
    'gears.title': GearsSettingsView,
    'settings.security.title': SecuritySettingsView,
    'settings.integrations.title': IntegrationsSettingsView,
    'settings.import.title': ImportSettingsView,
    'settings.users.title': UsersSettingsView,
    'settings.idp.title': IdentityProvidersSettingsView,
    'settings.server.title': ServerSettingsView,
  }

  it.each(Object.entries(pages))('%s starts with the page header', async (title, view) => {
    vi.mocked(apiFetch).mockReturnValue(new Promise(() => {}))
    const wrapper = await mountPart(view)

    expect(wrapper.getComponent(PageHeader).props('title')).toBe(i18n.global.t(title))
    expect(wrapper.findAll('h1')).toHaveLength(1)
  })

  it('leaves the only h1 to the page inside the settings layout', async () => {
    vi.mocked(apiFetch).mockReturnValue(new Promise(() => {}))
    const wrapper = await mountPart(SettingsView)

    expect(wrapper.text()).toContain(i18n.global.t('settings.title'))
    expect(wrapper.find('h1').exists()).toBe(false)
  })

  it.each(Object.entries({ ...pages, user: UserDetailView }))(
    '%s shows a failed read inside a card, with a retry',
    async (_title, view) => {
      vi.mocked(apiFetch).mockRejectedValue(new Error('down'))
      const wrapper = await mountPart(view)

      const errors = wrapper.findAllComponents(ErrorState)
      expect(errors.length).toBeGreaterThan(0)
      for (const error of errors) {
        expect(error.element.closest('[data-slot="card"]')).not.toBeNull()
        expect(error.find('button').exists()).toBe(true)
      }
    },
  )
})

describe('settings sections', () => {
  const own = { hasLocalPassword: true, mfaEnabled: false, resume: null }
  const user = { userId: USER_ID, resume: null }
  const sections: [string, Component, Record<string, unknown>][] = [
    ['settings.security.mfa.title', MfaCard, { hasLocalPassword: true, resume: null }],
    ['settings.security.linked.title', LinkedAccountsCard, own],
    ['settings.security.sessions.title', SessionsCard, {}],
    ['settings.security.devices.title', KnownDevicesCard, own],
    ['settings.security.apiKeys.title', ApiKeysCard, own],
    ['settings.users.identityProviders.title', UserIdentityProvidersList, user],
    ['settings.users.sessions.title', UserSessionsList, user],
    ['settings.users.apiKeys.title', UserApiKeysList, user],
    ['settings.users.comments.title', UserActivityCommentsList, user],
    ['settings.profile.defaultGear.title', DefaultGearCard, {}],
    ['settings.profile.blockedUsers.title', BlockedUsersCard, {}],
    ['settings.import.history.title', BulkImportHistory, {}],
    ['settings.server.email.title', EmailCard, {}],
    ['settings.server.logs.title', LogsTab, {}],
  ]

  it.each(sections)(
    '%s keeps its title over a failed read, and retries',
    async (title, card, props) => {
      vi.mocked(apiFetch).mockRejectedValue(new Error('down'))
      const wrapper = await mountPart(card, props)

      expect(wrapper.get('[data-slot="card"] h2').text()).toBe(i18n.global.t(title))
      const calls = vi.mocked(apiFetch).mock.calls.length
      await wrapper.getComponent(ErrorState).get('button').trigger('click')
      await flushPromises()
      expect(vi.mocked(apiFetch).mock.calls.length).toBeGreaterThan(calls)
    },
  )
})

describe('settings actions that cannot be undone', () => {
  /** The variant of the button with the given text or accessible name. */
  function variantOf(wrapper: Awaited<ReturnType<typeof mountPart>>, name: string) {
    return wrapper
      .findAllComponents(Button)
      .find((button) => button.text() === name || button.attributes('aria-label') === name)
      ?.props('variant')
  }

  it('unlinks the identity provider of a user with a destructive button', async () => {
    const link = {
      id: 'link-1',
      user_id: USER_ID,
      idp_id: 'idp-1',
      idp_subject: 'subject',
      linked_at: '2026-01-01T00:00:00Z',
      idp_name: 'Keycloak',
    }
    vi.mocked(apiFetch).mockResolvedValue({ items: [link], next: null })
    const wrapper = await mountPart(UserIdentityProvidersList, { userId: USER_ID, resume: null })

    expect(variantOf(wrapper, i18n.global.t('settings.users.identityProviders.unlink'))).toBe(
      'ghostDestructive',
    )
  })

  it('clears the server logs with a destructive button', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ items: [], num_records: 200, next_cursor: '0' })
    const wrapper = await mountPart(LogsTab)

    expect(variantOf(wrapper, i18n.global.t('settings.server.logs.clear'))).toBe(
      'outlineDestructive',
    )
  })

  it('forgets every device and signs out everywhere with destructive buttons', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ items: [], next: null })
    const devices = await mountPart(KnownDevicesCard, {
      hasLocalPassword: true,
      mfaEnabled: false,
      resume: null,
    })
    const sessions = await mountPart(SessionsCard)

    expect(variantOf(devices, i18n.global.t('settings.security.devices.forgetAll'))).toBe(
      'outlineDestructive',
    )
    expect(variantOf(sessions, i18n.global.t('settings.security.sessions.signOutEverywhere'))).toBe(
      'outlineDestructive',
    )
  })
})
