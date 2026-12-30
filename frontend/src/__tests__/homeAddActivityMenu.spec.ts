import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import i18n from '@/i18n'
import HomeView from '@/features/home/views/HomeView.vue'

const { uploadMutation } = await vi.hoisted(async () => {
  const { ref } = await import('vue')
  return {
    uploadMutation: {
      isPending: ref(false),
      mutate: vi.fn<(file: File) => void>(),
    },
  }
})

vi.mock('@/features/upload/composables/useUpload', () => ({
  uploadErrorMessage: () => '',
  useIsUploading: () => uploadMutation.isPending,
  useUploadActivityFileMutation: () => uploadMutation,
}))

vi.mock('@/features/auth/composables/useCurrentUser', async () => {
  const { ref } = await import('vue')
  return {
    useCurrentUser: () => ({
      data: ref({ id: 'u1', name: 'Ana', username: 'ana', avatarUrl: null }),
    }),
  }
})

vi.mock('@/features/activities/composables/useActivityDetail', async () => {
  const { computed } = await import('vue')
  return { useDisplayUnits: () => computed(() => 'metric' as const) }
})

vi.mock('@/features/home/composables/useHome', async () => {
  const { ref } = await import('vue')
  const feed = () => ({
    data: ref({ pages: [] }),
    isPending: ref(false),
    isError: ref(false),
    hasNextPage: ref(false),
    isFetchingNextPage: ref(false),
    fetchNextPage: vi.fn<() => void>(),
    refetch: vi.fn<() => void>(),
  })
  const query = () => ({
    data: ref(undefined),
    isLoading: ref(false),
    isError: ref(false),
    refetch: vi.fn<() => void>(),
  })
  return {
    useActivityStatsQuery: query,
    useFollowersActivitiesFeed: feed,
    useGoalResultsQuery: query,
    useRefreshActivitiesMutation: () => ({ isPending: ref(false), mutate: vi.fn<() => void>() }),
    useUserActivitiesFeed: feed,
  }
})

vi.mock('@/features/streaks/composables/useStreaks', async () => {
  const { ref } = await import('vue')
  return {
    useMyWeeklyStreakQuery: () => ({
      data: ref(undefined),
      isError: ref(false),
      refetch: vi.fn<() => void>(),
    }),
  }
})

vi.mock('@/composables/useInfiniteScroll', () => ({ useInfiniteScroll: () => undefined }))

/** The create dialog, standing in for the real one so only its mounting and `open` are checked. */
const CreateDialogStub = {
  props: { open: Boolean },
  template: '<div data-testid="create-dialog" :data-open="open" />',
}

/** Stands in for everything on the page but the add activity menu. */
const pageStubs = {
  HomeProfileCard: true,
  UserDistanceStats: true,
  UserGoalResults: true,
  WeeklyStreakCard: true,
  WeeklyStreakCompactCard: true,
  HomeActivityCard: true,
  HomeActivityCardSkeleton: true,
  ActivityCreateDialog: CreateDialogStub,
}

/** A menu whose items are always rendered, each a button that emits `select`, as the menu does. */
const menuStubs = {
  DropdownMenu: { template: '<div><slot /></div>' },
  DropdownMenuTrigger: { template: '<div><slot /></div>' },
  DropdownMenuContent: { template: '<div><slot /></div>' },
  DropdownMenuItem: {
    props: { disabled: Boolean },
    emits: ['select'],
    template:
      '<button type="button" :disabled="disabled" @click="$emit(\'select\')"><slot /></button>',
  },
}

function mountHome() {
  return mount(HomeView, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: { ...pageStubs, ...menuStubs },
    },
  })
}

const label = (key: string) => i18n.global.t(key)

function item(wrapper: ReturnType<typeof mountHome>, text: string) {
  const found = wrapper.findAll('button').find((button) => button.text() === text)
  if (!found) {
    throw new Error(`No menu item "${text}"`)
  }
  return found
}

beforeEach(() => {
  uploadMutation.isPending.value = false
  uploadMutation.mutate.mockReset()
})

describe('Home add activity menu', () => {
  it('offers uploading a file and entering an activity by hand', () => {
    const wrapper = mountHome()

    expect(wrapper.text()).toContain(label('home.addActivity'))
    expect(item(wrapper, label('home.addActivityMenu.upload')).exists()).toBe(true)
    expect(item(wrapper, label('home.addActivityMenu.manual')).exists()).toBe(true)
  })

  it('opens the file picker from Upload file and uploads the chosen file', async () => {
    const wrapper = mountHome()
    const input = wrapper.find('input[type="file"]')
    const click = vi.spyOn(input.element as HTMLInputElement, 'click')

    await item(wrapper, label('home.addActivityMenu.upload')).trigger('click')
    expect(click).toHaveBeenCalledOnce()

    const file = new File(['<gpx/>'], 'ride.gpx')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')

    expect(uploadMutation.mutate).toHaveBeenCalledWith(file, expect.anything())
  })

  it('keeps the importing state, and holds Upload file while a file is importing', async () => {
    uploadMutation.isPending.value = true
    const wrapper = mountHome()

    expect(wrapper.text()).toContain(label('home.upload.uploading'))
    expect(item(wrapper, label('home.addActivityMenu.upload')).attributes('disabled')).toBeDefined()
    expect(
      item(wrapper, label('home.addActivityMenu.manual')).attributes('disabled'),
    ).toBeUndefined()
  })

  it('mounts the manual entry dialog, open, only once Manual entry is chosen', async () => {
    const wrapper = mountHome()
    expect(wrapper.find('[data-testid="create-dialog"]').exists()).toBe(false)

    await item(wrapper, label('home.addActivityMenu.manual')).trigger('click')
    await flushPromises()

    const dialog = wrapper.find('[data-testid="create-dialog"]')
    expect(dialog.exists()).toBe(true)
    expect(dialog.attributes('data-open')).toBe('true')
  })
})

describe('Home add activity menu (real menu)', () => {
  it('opens from the Add activity button with both items reachable by role', async () => {
    const wrapper = mount(HomeView, {
      attachTo: document.body,
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
        stubs: pageStubs,
      },
    })

    const trigger = wrapper
      .findAll('button')
      .find((button) => button.text() === label('home.addActivity'))!
    expect(trigger.attributes('aria-haspopup')).toBe('menu')
    await trigger.trigger('keydown', { key: 'Enter' })
    await flushPromises()

    const items = [...document.body.querySelectorAll('[role="menuitem"]')].map((node) =>
      node.textContent?.trim(),
    )
    expect(items).toEqual([
      label('home.addActivityMenu.upload'),
      label('home.addActivityMenu.manual'),
    ])
    wrapper.unmount()
  })
})
