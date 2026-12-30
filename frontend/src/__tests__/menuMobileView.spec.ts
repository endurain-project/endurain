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

function mountMenu() {
  return mount(MenuMobileView, {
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
}

describe('MenuMobileView', () => {
  it('links to every activities destination, the global map included', () => {
    const targets = mountMenu()
      .findAllComponents(RouterLinkStub)
      .map((link) => (link.props('to') as { name: string }).name)

    expect(targets).toEqual(
      expect.arrayContaining(['activities', 'calendar', 'summary', 'heatmap', 'globalmap']),
    )
  })

  it('shows a subtitle above each group, Training in a group of its own', () => {
    const wrapper = mountMenu()

    expect(wrapper.findAll('p.text-caption').map((p) => p.text())).toEqual([
      'Search',
      'Training',
      'Activities',
      'Gear',
      'Account',
      'Preferences',
    ])
    const trainingGroup = wrapper.findAll('p.text-caption')[1]!.element.parentElement!
    expect(trainingGroup.querySelectorAll('a')).toHaveLength(1)
    expect(trainingGroup.textContent).not.toContain('Search')
  })

  it('links Training to its section', () => {
    const targets = mountMenu()
      .findAllComponents(RouterLinkStub)
      .map((link) => (link.props('to') as { name: string }).name)

    expect(targets).toContain('training')
  })

  it('links Gear to its settings zone', () => {
    const targets = mountMenu()
      .findAllComponents(RouterLinkStub)
      .map((link) => (link.props('to') as { name: string }).name)

    expect(targets).toContain('settings-gears')
  })
})
