import { describe, expect, it, vi } from 'vitest'

import { mount, RouterLinkStub } from '@vue/test-utils'
import { ref } from 'vue'

import i18n from '@/i18n'
import MenuMobileView from '@/views/MenuMobileView.vue'

vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ id: '00000000-0000-4000-8000-000000000007' }) }),
}))
vi.mock('@/features/auth/composables/useSignOut', () => ({
  useSignOut: () => ({ signOut: vi.fn<() => Promise<void>>() }),
}))
vi.mock('@/features/core/composables/useUpdateCheck', () => ({
  useUpdateCheck: () => ({ updateAvailable: ref(false), latestVersion: ref(null) }),
}))

describe('MenuMobileView', () => {
  it('links to every activities destination, the global map included', () => {
    const targets = mount(MenuMobileView, {
      global: {
        plugins: [i18n],
        stubs: {
          RouterLink: RouterLinkStub,
          LocaleSwitcher: true,
          ThemeToggle: true,
          AppFooter: true,
        },
      },
    })
      .findAllComponents(RouterLinkStub)
      .map((link) => (link.props('to') as { name: string }).name)

    expect(targets).toEqual(
      expect.arrayContaining(['activities', 'summary', 'heatmap', 'globalmap']),
    )
  })
})
