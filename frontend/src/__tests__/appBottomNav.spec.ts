import { beforeEach, describe, expect, it, vi } from 'vitest'

import { mount, RouterLinkStub } from '@vue/test-utils'
import { nextTick } from 'vue'

import i18n from '@/i18n'
import AppBottomNav from '@/components/layout/AppBottomNav.vue'

const { hidden, refresh, uploading } = await vi.hoisted(async () => {
  const { ref } = await import('vue')
  return {
    refresh: { canRefresh: ref(true), isRefreshing: ref(false), refresh: vi.fn<() => void>() },
    uploading: ref(false),
    hidden: ref(false),
  }
})

vi.mock('@/composables/useHideOnScroll', () => ({ useHideOnScroll: () => hidden }))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))
vi.mock('@/features/notifications/composables/useNotifications', async () => {
  const { ref } = await import('vue')
  return { useUnreadNotificationsCount: () => ({ data: ref(0) }) }
})
vi.mock('@/features/home/composables/useActivityRefresh', () => ({
  useActivityRefresh: () => refresh,
}))
vi.mock('@/features/upload/composables/useUpload', () => ({
  uploadErrorMessage: () => '',
  useIsUploading: () => uploading,
  useUploadActivityFileMutation: () => ({ mutate: vi.fn<(file: File) => void>() }),
}))

const label = (key: string) => i18n.global.t(key)

/** Mounts the bar with a menu whose items are always rendered. */
function mountNav() {
  return mount(AppBottomNav, {
    global: {
      plugins: [i18n],
      stubs: {
        RouterLink: RouterLinkStub,
        DropdownMenu: { template: '<div><slot /></div>' },
        DropdownMenuTrigger: { template: '<div><slot /></div>' },
        DropdownMenuContent: { template: '<div><slot /></div>' },
        DropdownMenuItem: {
          props: { disabled: Boolean },
          emits: ['select'],
          template:
            '<button type="button" role="menuitem" :disabled="disabled" @click="$emit(\'select\')"><slot /></button>',
        },
      },
    },
  })
}

function menuItems(wrapper: ReturnType<typeof mountNav>) {
  return wrapper.findAll('[role="menuitem"]')
}

beforeEach(() => {
  refresh.canRefresh.value = true
  refresh.isRefreshing.value = false
  refresh.refresh.mockReset()
  uploading.value = false
  hidden.value = false
})

describe('AppBottomNav', () => {
  it('has the add button in the middle, between two destinations on each side', () => {
    const wrapper = mountNav()
    const names = wrapper
      .findAllComponents(RouterLinkStub)
      .map((link) => (link.props('to') as { name: string }).name)
    const slots = [...wrapper.get('nav').element.children]
    const add = wrapper.get(`button[aria-label="${label('home.addActivity')}"]`).element

    expect(names).toEqual(['home', 'health', 'notifications', 'menu'])
    expect(slots).toHaveLength(5)
    expect(slots[2]!.contains(add)).toBe(true)
  })

  it('offers uploading, manual entry and refreshing from the add button', async () => {
    const items = menuItems(mountNav())

    expect(items.map((item) => item.text())).toEqual([
      label('home.addActivityMenu.upload'),
      label('home.addActivityMenu.manual'),
      label('home.refresh.label'),
    ])
    await items[2]!.trigger('click')
    expect(refresh.refresh).toHaveBeenCalledOnce()
  })

  it('leaves refreshing out without a linked integration', () => {
    refresh.canRefresh.value = false

    expect(menuItems(mountNav()).map((item) => item.text())).not.toContain(
      label('home.refresh.label'),
    )
  })

  it('says on the add button that a refresh is running, and holds a second one', () => {
    refresh.isRefreshing.value = true
    const wrapper = mountNav()

    expect(wrapper.find(`button[aria-label="${label('home.refresh.refreshing')}"]`).exists()).toBe(
      true,
    )
    expect(menuItems(wrapper)[2]!.attributes('disabled')).toBeDefined()
  })

  it('says on the add button that a file is importing', () => {
    uploading.value = true

    expect(
      mountNav()
        .find(`button[aria-label="${label('home.upload.uploading')}"]`)
        .exists(),
    ).toBe(true)
  })

  it('slides away while the page scrolls down, yet comes back for the keyboard', async () => {
    const nav = mountNav().get('nav')
    expect(nav.classes()).not.toContain('translate-y-full')

    hidden.value = true
    await nextTick()
    expect(nav.classes()).toContain('translate-y-full')
    expect(nav.classes()).toContain('has-focus-visible:translate-y-0')
  })
})
