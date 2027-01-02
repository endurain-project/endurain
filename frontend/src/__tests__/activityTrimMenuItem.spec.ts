import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import { activityUuid, makeActivity } from './fixtures/activity'

import { downloadBlob } from '@/lib/download'
import {
  deleteActivity,
  downloadActivityFile,
  exportActivityFile,
  refetchActivityFileFromGarmin,
} from '@/features/activities/services/activities'
import i18n from '@/i18n'
import ActivityActionsMenu from '@/features/activities/components/ActivityActionsMenu.vue'

vi.mock('@/lib/download', () => ({ downloadBlob: vi.fn<typeof downloadBlob>() }))
vi.mock('@/features/activities/services/activities', () => ({
  deleteActivity: vi.fn<typeof deleteActivity>(),
  downloadActivityFile: vi.fn<typeof downloadActivityFile>(),
  exportActivityFile: vi.fn<typeof exportActivityFile>(),
  refetchActivityFileFromGarmin: vi.fn<typeof refetchActivityFileFromGarmin>(),
  uploadActivityMedia: vi.fn<() => Promise<unknown>>(),
}))
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({
    success: vi.fn<(message: string) => void>(),
    error: vi.fn<(message: string) => void>(),
    info: vi.fn<(message: string) => void>(),
  }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
}))

const { t } = i18n.global

/** Stands in for the popover, which only mounts once opened, so items are plain buttons here. */
const MENU_STUBS = {
  DropdownMenu: { template: '<div><slot /></div>' },
  DropdownMenuContent: { template: '<div><slot /></div>' },
  DropdownMenuTrigger: { template: '<div><slot /></div>' },
  DropdownMenuSeparator: { template: '<hr />' },
  DropdownMenuItem: {
    emits: ['select'],
    template: '<button type="button" @click="$emit(\'select\')"><slot /></button>',
  },
  ActivityEditDialog: true,
  ConfirmDialog: true,
}

function mountMenu(trimmable: boolean, trimming = false) {
  return mount(ActivityActionsMenu, {
    props: { activity: makeActivity({ id: activityUuid(3) }), trimmable, trimming },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: MENU_STUBS,
    },
  })
}

function trimItem(wrapper: ReturnType<typeof mountMenu>) {
  return wrapper.find('[data-testid="trim-item"]')
}

describe('ActivityActionsMenu trim item', () => {
  beforeEach(() => {
    vi.mocked(deleteActivity).mockReset()
    vi.mocked(downloadActivityFile).mockReset()
    vi.mocked(exportActivityFile).mockReset()
    vi.mocked(refetchActivityFileFromGarmin).mockReset()
  })

  it('reads "Trim" while the strip is closed', () => {
    const wrapper = mountMenu(true)

    expect(trimItem(wrapper).text()).toBe(t('activities.trim.title'))
  })

  it('reads "Done trimming" while the strip is open', () => {
    const wrapper = mountMenu(true, true)

    expect(trimItem(wrapper).text()).toBe(t('activities.trim.close'))
  })

  it('asks to open the strip when it is picked', async () => {
    const wrapper = mountMenu(true)

    await trimItem(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.emitted('update:trimming')).toEqual([[true]])
  })

  it('is not offered where the caller says the activity cannot be trimmed, as on a feed card', () => {
    const wrapper = mountMenu(false)

    expect(trimItem(wrapper).exists()).toBe(false)
    expect(wrapper.text()).not.toContain(t('activities.trim.title'))
  })

  it('sits beside Edit, where the other things you do to an activity live', () => {
    const labels = mountMenu(true)
      .findAll('button')
      .map((button) => button.text())
      .filter((text) => text.length > 0)

    expect(labels.indexOf(t('activities.trim.title'))).toBeGreaterThan(
      labels.indexOf(t('activities.actions.edit')),
    )
  })
})
