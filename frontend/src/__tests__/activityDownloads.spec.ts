import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityDownloads } from '@/features/activities/types'

import i18n from '@/i18n'
import { downloadBlob } from '@/lib/download'
import { downloadActivityFile, exportActivityFile } from '@/features/activities/services/activities'
import ActivityActionsMenu from '@/features/activities/components/ActivityActionsMenu.vue'

import { activityUuid, makeActivity } from './fixtures/activity'

const { toastError } = vi.hoisted(() => ({ toastError: vi.fn<(message: string) => void>() }))

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ success: vi.fn<(message: string) => void>(), error: toastError }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
}))
vi.mock('@/lib/download', () => ({ downloadBlob: vi.fn<typeof downloadBlob>() }))
vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  downloadActivityFile: vi.fn<typeof downloadActivityFile>(),
  exportActivityFile: vi.fn<typeof exportActivityFile>(),
}))

const { t } = i18n.global
const ACTIVITY_ID = activityUuid(3)

function mountMenu(downloads?: ActivityDownloads) {
  return mount(ActivityActionsMenu, {
    props: { activity: makeActivity({ id: ACTIVITY_ID }), downloads },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: {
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
      },
    },
  })
}

function item(wrapper: ReturnType<typeof mountMenu>, label: string) {
  const found = wrapper.findAll('button').find((button) => button.text() === label)
  if (!found) {
    throw new Error(`No menu item "${label}"`)
  }
  return found
}

describe('ActivityActionsMenu downloads', () => {
  beforeEach(() => {
    vi.mocked(downloadBlob).mockReset()
    toastError.mockReset()
    vi.mocked(downloadActivityFile).mockReset()
    vi.mocked(exportActivityFile).mockReset()
  })

  it('offers no download where the menu is given none, as on a feed card', () => {
    const wrapper = mountMenu()

    expect(wrapper.text()).not.toContain(t('activities.actions.exportTcx'))
    expect(wrapper.text()).not.toContain(t('activities.actions.exportGpx'))
  })

  it('offers the original file named by its format, GPX and TCX', () => {
    const wrapper = mountMenu({ originalFormat: 'fit', canExportGpx: true })

    expect(wrapper.text()).toContain(t('activities.actions.downloadOriginal', { format: 'FIT' }))
    expect(wrapper.text()).toContain(t('activities.actions.exportGpx'))
    expect(wrapper.text()).toContain(t('activities.actions.exportTcx'))
  })

  it('leaves out the original without one, and GPX without a position', () => {
    const wrapper = mountMenu({ originalFormat: null, canExportGpx: false })

    expect(wrapper.text()).not.toContain(
      t('activities.actions.downloadOriginal', { format: 'FIT' }),
    )
    expect(wrapper.text()).not.toContain(t('activities.actions.exportGpx'))
    expect(wrapper.text()).toContain(t('activities.actions.exportTcx'))
  })

  it('saves the original file under its format', async () => {
    const blob = new Blob(['fit'])
    vi.mocked(downloadActivityFile).mockResolvedValue(blob)
    const wrapper = mountMenu({ originalFormat: 'fit', canExportGpx: true })

    await item(wrapper, t('activities.actions.downloadOriginal', { format: 'FIT' })).trigger(
      'click',
    )
    await flushPromises()

    expect(downloadActivityFile).toHaveBeenCalledExactlyOnceWith(ACTIVITY_ID)
    expect(downloadBlob).toHaveBeenCalledExactlyOnceWith(blob, `activity_${ACTIVITY_ID}.fit`)
  })

  it('saves the activity written as GPX', async () => {
    const blob = new Blob(['<gpx/>'])
    vi.mocked(exportActivityFile).mockResolvedValue(blob)
    const wrapper = mountMenu({ originalFormat: null, canExportGpx: true })

    await item(wrapper, t('activities.actions.exportGpx')).trigger('click')
    await flushPromises()

    expect(exportActivityFile).toHaveBeenCalledExactlyOnceWith(ACTIVITY_ID, 'gpx')
    expect(downloadBlob).toHaveBeenCalledExactlyOnceWith(blob, `activity_${ACTIVITY_ID}.gpx`)
  })

  it('tells the owner when a download fails and saves nothing', async () => {
    vi.mocked(exportActivityFile).mockRejectedValue(new Error('boom'))
    const wrapper = mountMenu({ originalFormat: null, canExportGpx: false })

    await item(wrapper, t('activities.actions.exportTcx')).trigger('click')
    await flushPromises()

    expect(downloadBlob).not.toHaveBeenCalled()
    expect(toastError).toHaveBeenCalledExactlyOnceWith(t('activities.actions.downloadError'))
  })
})
