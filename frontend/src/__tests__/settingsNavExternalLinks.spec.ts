import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { PublicServerSettings } from '@/features/config/types'

import { useAuthStore } from '@/features/auth/stores/auth'
import { DEFAULT_PUBLIC_SERVER_SETTINGS } from '@/features/config/services/serverSettings'
import SettingsNav from '@/features/settings/components/SettingsNav.vue'
import { SETTINGS_ZONES } from '@/features/settings/settingsNav'
import i18n, { loadLocaleMessages } from '@/i18n'
import { apiFetch } from '@/services/http'

const serverSettings = ref<PublicServerSettings>(DEFAULT_PUBLIC_SERVER_SETTINGS)
const isAdmin = ref(false)

vi.mock('@/features/config/composables/usePublicServerSettings', () => ({
  usePublicServerSettings: () => ({ serverSettings }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useIsAdmin: () => isAdmin,
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** The members of the administrator's server settings that the menu and their mapping read. */
function adminSettings(url: string | null) {
  return { admin_console_url: url, step_up_fields: [] }
}

let wrapper: Awaited<ReturnType<typeof mountNav>> | undefined

/** Mounts the sidebar on the profile zone, signed in. */
async function mountNav() {
  const stub = { template: '<div />' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: SETTINGS_ZONES.map(({ name }) => ({
      path: `/settings/${name}`,
      name,
      component: stub,
    })),
  })
  await router.push({ name: 'settings-profile' })
  const pinia = createPinia()
  useAuthStore(pinia).$patch({ isAuthenticated: true })
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const mounted = mount(SettingsNav, {
    attachTo: document.body,
    global: { plugins: [i18n, router, pinia, [VueQueryPlugin, { queryClient }]] },
  })
  await flushPromises()
  return mounted
}

/** The external links of the sidebar rail, as `[text, href]`. */
function externalLinks() {
  return wrapper!.findAll('nav a[target="_blank"]').map((link) => {
    expect(link.attributes('rel')).toBe('noopener noreferrer')
    return [link.text(), link.attributes('href')]
  })
}

/** Opens the menu of small screens and returns the addresses of its external links. */
async function menuLinks() {
  await wrapper!.find('button').trigger('keydown', { key: 'Enter' })
  await flushPromises()
  const links = [...document.body.querySelectorAll('[role="menu"] a[target="_blank"]')]
  return links.map((link) => link.getAttribute('href'))
}

beforeEach(() => {
  serverSettings.value = DEFAULT_PUBLIC_SERVER_SETTINGS
  isAdmin.value = false
  vi.mocked(apiFetch).mockResolvedValue(adminSettings(null))
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  i18n.global.locale.value = 'en'
  vi.clearAllMocks()
})

describe('SettingsNav account links', () => {
  beforeEach(async () => {
    await loadLocaleMessages('de')
    serverSettings.value = {
      ...DEFAULT_PUBLIC_SERVER_SETTINGS,
      account_portal_links: [
        { url: '/billing/', label: 'Manage account', translations: { de: 'Konto verwalten' } },
        { url: 'https://help.example.org', label: 'Help centre' },
      ],
    }
  })

  it('shows each link in order to a regular user', async () => {
    wrapper = await mountNav()

    expect(externalLinks()).toEqual([
      ['Manage account', '/billing/'],
      ['Help centre', 'https://help.example.org'],
    ])
  })

  it("shows the translation for the user's language, and the label without one", async () => {
    wrapper = await mountNav()

    i18n.global.locale.value = 'de'
    await flushPromises()

    expect(externalLinks().map(([text]) => text)).toEqual(['Konto verwalten', 'Help centre'])
  })

  it('lists the links in the menu of small screens too', async () => {
    wrapper = await mountNav()

    expect(await menuLinks()).toEqual(['/billing/', 'https://help.example.org'])
  })

  it('shows no link when none is set', async () => {
    serverSettings.value = DEFAULT_PUBLIC_SERVER_SETTINGS

    wrapper = await mountNav()

    expect(externalLinks()).toEqual([])
  })
})

describe('SettingsNav admin console link', () => {
  it('shows the link to an administrator, in the sidebar and in the menu', async () => {
    isAdmin.value = true
    vi.mocked(apiFetch).mockResolvedValue(adminSettings('/admin/'))

    wrapper = await mountNav()

    expect(externalLinks()).toEqual([['Admin console', '/admin/']])
    expect(await menuLinks()).toEqual(['/admin/'])
    expect(apiFetch).toHaveBeenCalledWith('/server-settings', expect.anything())
  })

  it('neither asks for the link nor shows it to anyone else', async () => {
    vi.mocked(apiFetch).mockResolvedValue(adminSettings('/admin/'))

    wrapper = await mountNav()

    expect(externalLinks()).toEqual([])
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('shows no link when none is set', async () => {
    isAdmin.value = true

    wrapper = await mountNav()

    expect(externalLinks()).toEqual([])
  })
})
