import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import type { PublicServerSettings } from '@/features/config/types'

import { DEFAULT_PUBLIC_SERVER_SETTINGS } from '@/features/config/services/serverSettings'
import SettingsNav from '@/features/settings/components/SettingsNav.vue'
import { SETTINGS_ZONES } from '@/features/settings/settingsNav'
import i18n, { loadLocaleMessages } from '@/i18n'

const serverSettings = ref<PublicServerSettings>(DEFAULT_PUBLIC_SERVER_SETTINGS)

vi.mock('@/features/config/composables/usePublicServerSettings', () => ({
  usePublicServerSettings: () => ({ serverSettings }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useIsAdmin: () => ref(false),
}))

/** Mounts the sidebar on the profile zone. */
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
  return mount(SettingsNav, { attachTo: document.body, global: { plugins: [i18n, router] } })
}

/** The external links of the sidebar rail, as `[text, href]`. */
function externalLinks(wrapper: Awaited<ReturnType<typeof mountNav>>) {
  return wrapper.findAll('nav a[target="_blank"]').map((link) => {
    expect(link.attributes('rel')).toBe('noopener noreferrer')
    return [link.text(), link.attributes('href')]
  })
}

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

  afterEach(() => {
    i18n.global.locale.value = 'en'
  })

  it('shows each link in order to a regular user', async () => {
    const wrapper = await mountNav()

    expect(externalLinks(wrapper)).toEqual([
      ['Manage account', '/billing/'],
      ['Help centre', 'https://help.example.org'],
    ])
  })

  it("shows the translation for the user's language, and the label without one", async () => {
    const wrapper = await mountNav()

    i18n.global.locale.value = 'de'
    await flushPromises()

    expect(externalLinks(wrapper).map(([text]) => text)).toEqual(['Konto verwalten', 'Help centre'])
  })

  it('lists the links in the menu of small screens too', async () => {
    const wrapper = await mountNav()

    await wrapper.find('button').trigger('keydown', { key: 'Enter' })
    await flushPromises()

    const links = [...document.body.querySelectorAll('[role="menu"] a[target="_blank"]')]
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/billing/',
      'https://help.example.org',
    ])
    wrapper.unmount()
  })

  it('shows no link when none is set', async () => {
    serverSettings.value = DEFAULT_PUBLIC_SERVER_SETTINGS

    const wrapper = await mountNav()

    expect(externalLinks(wrapper)).toEqual([])
  })
})
