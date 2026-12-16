import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityDownloads } from '@/features/activities/types'

import i18n from '@/i18n'
import { downloadBlob } from '@/lib/download'
import { HttpError } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'
import {
  downloadActivityFile,
  exportActivityFile,
  refetchActivityFileFromGarmin,
} from '@/features/activities/services/activities'
import ActivityActionsMenu from '@/features/activities/components/ActivityActionsMenu.vue'

import { activityUuid, makeActivity } from './fixtures/activity'

const { toastError, toastSuccess, routerPush } = vi.hoisted(() => ({
  toastError: vi.fn<(message: string) => void>(),
  toastSuccess: vi.fn<(message: string) => void>(),
  routerPush: vi.fn<(to: unknown) => Promise<void>>(),
}))

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({
    success: toastSuccess,
    error: toastError,
    info: vi.fn<(message: string) => void>(),
  }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush }),
}))
vi.mock('@/lib/download', () => ({ downloadBlob: vi.fn<typeof downloadBlob>() }))
vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  downloadActivityFile: vi.fn<typeof downloadActivityFile>(),
  exportActivityFile: vi.fn<typeof exportActivityFile>(),
  refetchActivityFileFromGarmin: vi.fn<typeof refetchActivityFileFromGarmin>(),
}))

const { t } = i18n.global
const ACTIVITY_ID = activityUuid(3)

const ORIGINAL_MISSING = new HttpError(
  404,
  'Not Found',
  null,
  'urn:endurain:error:original-file-missing',
)

function mountMenu(
  downloads?: Partial<ActivityDownloads>,
  queryClient: QueryClient = new QueryClient(),
) {
  return mount(ActivityActionsMenu, {
    props: {
      activity: makeActivity({ id: ACTIVITY_ID }),
      downloads: downloads && {
        originalFormat: null,
        canExportGpx: false,
        canRefetchFromGarmin: false,
        ...downloads,
      },
    },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient }]],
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
    toastSuccess.mockReset()
    routerPush.mockReset()
    vi.mocked(downloadActivityFile).mockReset()
    vi.mocked(exportActivityFile).mockReset()
    vi.mocked(refetchActivityFileFromGarmin).mockReset()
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

  it('stops offering an original whose bytes are gone from storage', async () => {
    vi.mocked(downloadActivityFile).mockRejectedValue(ORIGINAL_MISSING)
    const queryClient = new QueryClient()
    queryClient.setQueryData(queryKeys.activities.originalFile(ACTIVITY_ID), 'fit')
    const wrapper = mountMenu({ originalFormat: 'fit' }, queryClient)

    await item(wrapper, t('activities.actions.downloadOriginal', { format: 'FIT' })).trigger(
      'click',
    )
    await flushPromises()

    expect(queryClient.getQueryData(queryKeys.activities.originalFile(ACTIVITY_ID))).toBeNull()
    expect(downloadBlob).not.toHaveBeenCalled()
  })

  it('points to Garmin Connect when a missing original can be fetched from it again', async () => {
    vi.mocked(downloadActivityFile).mockRejectedValue(ORIGINAL_MISSING)
    const wrapper = mountMenu({ originalFormat: 'fit', canRefetchFromGarmin: true })

    await item(wrapper, t('activities.actions.downloadOriginal', { format: 'FIT' })).trigger(
      'click',
    )
    await flushPromises()

    expect(toastError).toHaveBeenCalledExactlyOnceWith(
      t('activities.actions.originalMissingRefetch'),
    )
  })

  it('asks for the same file again when a missing original has no provider to fetch it from', async () => {
    vi.mocked(downloadActivityFile).mockRejectedValue(ORIGINAL_MISSING)
    const wrapper = mountMenu({ originalFormat: 'gpx' })

    await item(wrapper, t('activities.actions.downloadOriginal', { format: 'GPX' })).trigger(
      'click',
    )
    await flushPromises()

    expect(toastError).toHaveBeenCalledExactlyOnceWith(
      t('activities.actions.originalMissingUpload'),
    )
  })

  it('offers to fetch the original from Garmin Connect only while it is missing', () => {
    const missing = mountMenu({ originalFormat: null, canRefetchFromGarmin: true })
    const present = mountMenu({ originalFormat: 'fit', canRefetchFromGarmin: true })
    const notFromGarmin = mountMenu({ originalFormat: null })

    expect(missing.text()).toContain(t('activities.actions.refetchFromGarmin'))
    expect(present.text()).not.toContain(t('activities.actions.refetchFromGarmin'))
    expect(notFromGarmin.text()).not.toContain(t('activities.actions.refetchFromGarmin'))
  })

  it('tells the owner once the original is fetched from Garmin Connect', async () => {
    vi.mocked(refetchActivityFileFromGarmin).mockResolvedValue(makeActivity({ id: ACTIVITY_ID }))
    const wrapper = mountMenu({ originalFormat: null, canRefetchFromGarmin: true })

    await item(wrapper, t('activities.actions.refetchFromGarmin')).trigger('click')
    await flushPromises()

    expect(refetchActivityFileFromGarmin).toHaveBeenCalledExactlyOnceWith(ACTIVITY_ID)
    expect(toastSuccess).toHaveBeenCalledExactlyOnceWith(t('activities.actions.refetchSuccess'))
    expect(routerPush).not.toHaveBeenCalled()
  })

  it('opens the multisport activity the fetched file grouped the activity under', async () => {
    const parentId = activityUuid(8)
    vi.mocked(refetchActivityFileFromGarmin).mockResolvedValue(
      makeActivity({ id: ACTIVITY_ID, parentActivityId: parentId }),
    )
    const wrapper = mountMenu({ originalFormat: null, canRefetchFromGarmin: true })

    await item(wrapper, t('activities.actions.refetchFromGarmin')).trigger('click')
    await flushPromises()

    expect(toastSuccess).toHaveBeenCalledExactlyOnceWith(t('activities.actions.refetchGrouped'))
    expect(routerPush).toHaveBeenCalledExactlyOnceWith({
      name: 'activity',
      params: { id: parentId },
    })
  })

  it('tells the owner when the original cannot be fetched from Garmin Connect', async () => {
    vi.mocked(refetchActivityFileFromGarmin).mockRejectedValue(new Error('failed'))
    const wrapper = mountMenu({ originalFormat: null, canRefetchFromGarmin: true })

    await item(wrapper, t('activities.actions.refetchFromGarmin')).trigger('click')
    await flushPromises()

    expect(toastError).toHaveBeenCalledExactlyOnceWith(t('activities.actions.refetchError'))
    expect(routerPush).not.toHaveBeenCalled()
  })
})
