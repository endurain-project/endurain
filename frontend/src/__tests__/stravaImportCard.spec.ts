import { describe, expect, it, vi } from 'vitest'

import { ref } from 'vue'
import { mount, RouterLinkStub } from '@vue/test-utils'

import i18n from '@/i18n'
import StravaImportCard from '@/features/import/components/StravaImportCard.vue'

const mutation = { isPending: ref(false), mutate: vi.fn<() => void>() }

vi.mock('@/features/import/composables/useImport', () => ({
  useBulkImportFromArchiveMutation: () => mutation,
  useBulkImportFromFolderMutation: () => mutation,
  useBulkImportJob: () => ref(null),
  useImportStravaBikesMutation: () => mutation,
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
