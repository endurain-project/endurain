import { describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import ActivityGallery from '@/features/activities/components/ActivityGallery.vue'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>().mockResolvedValue([]),
}))

vi.mock('@/features/auth/stores/auth', () => ({
  useAuthStore: () => ({ isAuthenticated: true }),
}))

describe('ActivityGallery', () => {
  it('fits the whole static thumbnail inside its slide', async () => {
    const wrapper = mount(ActivityGallery, {
      props: { activityId: 'activity-id', thumbnailUrl: '/thumbnail.webp' },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      },
    })
    await flushPromises()

    const thumbnail = wrapper.get('img[src="/thumbnail.webp"]')

    expect(thumbnail.classes()).toContain('object-contain')
    expect(thumbnail.classes()).not.toContain('object-cover')
  })
})
