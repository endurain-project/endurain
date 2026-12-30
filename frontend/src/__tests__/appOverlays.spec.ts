import { beforeEach, describe, expect, it, vi } from 'vitest'

import { mount, shallowMount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import App from '@/App.vue'
import {
  floatPinnedActivities,
  pinActivities,
} from '@/features/activities/composables/usePinnedActivities'
import { useAuthStore } from '@/features/auth/stores/auth'
import i18n from '@/i18n'

import { activityUuid, makeActivity } from './fixtures/activity'

const configError = ref(false)
const upgradeInProgress = ref(false)

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ meta: {} }),
}))
vi.mock('@/features/config/composables/useAppConfig', () => ({
  useAppConfig: () => ({ config: ref({ enabledLocales: [] }), configError }),
}))
vi.mock('@/features/upgrade/composables/useUpgradeInProgress', () => ({
  useUpgradeInProgress: () => ({ upgradeInProgress }),
  useUpgradeStatusQuery: () => ({ data: ref() }),
}))

/** Shows the app shell once and returns the text of the screen and how many languages it offers. */
function showShell({ restoreFailed = false } = {}) {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().restoreFailed = restoreFailed
  const wrapper = mount(App, {
    global: {
      plugins: [pinia, i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
    },
  })
  const shown = {
    text: wrapper.text(),
    languages: wrapper.findAll('#locale-select option').length,
  }
  wrapper.unmount()
  return shown
}

beforeEach(() => {
  configError.value = false
  upgradeInProgress.value = false
})

describe('the screens that replace the app', () => {
  it('offers the languages while the server is upgrading', () => {
    upgradeInProgress.value = true

    const { text, languages } = showShell()

    expect(text).toContain(i18n.global.t('app.upgrade.title'))
    expect(languages).toBeGreaterThan(1)
  })

  it('offers the languages when the server cannot be reached', () => {
    configError.value = true

    const { text, languages } = showShell()

    expect(text).toContain(i18n.global.t('app.configError.title'))
    expect(languages).toBeGreaterThan(1)
  })

  it('offers the languages when the session could not be checked', () => {
    const { text, languages } = showShell({ restoreFailed: true })

    expect(text).toContain(i18n.global.t('app.sessionRestoreError'))
    expect(languages).toBeGreaterThan(1)
  })
})

describe('the end of a session', () => {
  it("drops the user's pinned uploads, so the next user of the tab does not see them", () => {
    const feed = {
      pages: [{ items: [], nextCursor: null, owners: new Map() }],
      pageParams: [null],
    }
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.isAuthenticated = true
    const wrapper = shallowMount(App, { global: { plugins: [pinia, i18n] } })
    pinActivities([makeActivity({ id: activityUuid(1) })])
    expect(floatPinnedActivities(feed)?.pages[0]?.items).toHaveLength(1)

    auth.isAuthenticated = false

    expect(floatPinnedActivities(feed)?.pages[0]?.items).toEqual([])
    wrapper.unmount()
  })
})
