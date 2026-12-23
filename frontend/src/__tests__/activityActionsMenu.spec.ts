import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { describe, expect, it, vi } from 'vitest'

import type { ActivityMedia, ActivitySummary } from '@/features/activities/types'

import ActivityActionsMenu from '@/features/activities/components/ActivityActionsMenu.vue'
import { uploadActivityMedia } from '@/features/activities/services/activityMedia'
import i18n from '@/i18n'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn<() => void>() }) }))
vi.mock('@/features/activities/services/activityMedia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activityMedia')>()),
  uploadActivityMedia: vi.fn<typeof uploadActivityMedia>(),
}))

describe('ActivityActionsMenu photo upload', () => {
  it('says that the photo is uploading until it is stored', async () => {
    let store!: (media: ActivityMedia) => void
    vi.mocked(uploadActivityMedia).mockReturnValue(
      new Promise((resolve) => {
        store = resolve
      }),
    )
    const wrapper = mount(ActivityActionsMenu, {
      props: { activity: { id: 'a1', name: 'Ride', parentActivityId: null } as ActivitySummary },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
        stubs: { ActivityEditDialog: true, ConfirmDialog: true },
      },
    })
    expect(wrapper.find('[role="status"]').exists()).toBe(false)

    const input = wrapper.get('input[type="file"]')
    const photo = new File(['x'], 'photo.jpg', { type: 'image/jpeg' })
    Object.defineProperty(input.element, 'files', { value: [photo] })
    await input.trigger('change')
    await flushPromises()
    expect(wrapper.get('[role="status"]').text()).toBe('Uploading…')

    store({} as ActivityMedia)
    await flushPromises()
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
  })
})
