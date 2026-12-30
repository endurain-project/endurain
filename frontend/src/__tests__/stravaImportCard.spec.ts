import { describe, expect, it, vi } from 'vitest'

import { nextTick, ref } from 'vue'
import { mount, RouterLinkStub } from '@vue/test-utils'

import i18n from '@/i18n'
import StravaImportCard from '@/features/import/components/StravaImportCard.vue'

const mutation = { isPending: ref(false), mutate: vi.fn<() => void>() }
const bikesPending = ref(false)
const percent = ref<number | null>(null)

vi.mock('@/features/import/composables/useImport', () => ({
  useBulkImportFromArchiveMutation: () => ({ ...mutation, percent }),
  useBulkImportFromFolderMutation: () => mutation,
  useBulkImportJob: () => ref(null),
  useImportStravaBikesMutation: () => ({ ...mutation, isPending: bikesPending }),
  useImportStravaShoesMutation: () => mutation,
  useImportStravaComponentsMutation: () => mutation,
}))

describe('StravaImportCard privacy notice', () => {
  it('says privacy zones and visibility are not imported, with a link to the privacy settings', () => {
    const wrapper = mount(StravaImportCard, {
      global: { plugins: [i18n], stubs: { RouterLink: RouterLinkStub } },
    })

    const notice = wrapper.get('[role="status"]')
    expect(notice.text()).toContain(i18n.global.t('settings.import.strava.privacyNotice'))
    const link = notice.findComponent(RouterLinkStub)
    expect(link.props('to')).toEqual({ name: 'settings-profile', query: { tab: 'privacy' } })
    expect(link.text()).toBe(i18n.global.t('settings.import.strava.privacyNoticeLink'))
  })
})

describe('StravaImportCard import menu', () => {
  it('offers to import everything in the export, from a ZIP or the server folder', () => {
    const wrapper = mount(StravaImportCard, {
      global: {
        plugins: [i18n],
        stubs: {
          RouterLink: RouterLinkStub,
          DropdownMenu: { template: '<div><slot /></div>' },
          DropdownMenuTrigger: { template: '<div><slot /></div>' },
          DropdownMenuContent: { template: '<div><slot /></div>' },
          DropdownMenuItem: { template: '<button type="button"><slot /></button>' },
          DropdownMenuSeparator: true,
        },
      },
    })

    const items = wrapper.findAll('button').map((button) => button.text())
    expect(items).toContain('Import everything (upload ZIP)')
    expect(items).toContain('Import everything (server folder)')
    expect(wrapper.text()).toContain('activities, photos and gear')
  })
})

describe('StravaImportCard uploads', () => {
  it('shows the progress of the export and that a gear file is uploading', async () => {
    const wrapper = mount(StravaImportCard, {
      global: { plugins: [i18n], stubs: { RouterLink: RouterLinkStub } },
    })
    expect(wrapper.text()).not.toContain('Uploading…')

    bikesPending.value = true
    await nextTick()
    expect(wrapper.text()).toContain('Uploading…')
    expect(wrapper.find('[role="progressbar"]').exists()).toBe(false)

    bikesPending.value = false
    percent.value = 42
    await nextTick()
    expect(wrapper.get('[role="progressbar"]').attributes('aria-valuenow')).toBe('42')
    percent.value = null
  })
})
