import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { ActivityDetail } from '@/features/activities/types'
import { fetchActivityDetail, fetchActivityLegs } from '@/features/activities/services/activities'
import { makeActivity, makeActivitySummary, activityUuid } from './fixtures/activity'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import ActivityDetailView from '@/features/activities/views/ActivityDetailView.vue'

const { route } = vi.hoisted(() => ({ route: { params: {} as Record<string, unknown> } }))

vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
  RouterLink: { template: '<a><slot /></a>' },
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  fetchActivityDetail: vi.fn<typeof fetchActivityDetail>(),
  fetchActivityLegs: vi.fn<typeof fetchActivityLegs>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

async function mountView() {
  const wrapper = mount(ActivityDetailView, {
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
  })
  await flushPromises()
  return wrapper
}

describe('ActivityDetailView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(fetchActivityDetail).mockReset()
    vi.mocked(fetchActivityLegs).mockReset()
  })

  it.each(['1', 'abc'])(
    'shows the not-found state without a request when the id %s is not a UUID',
    async (id) => {
      route.params = { id }

      const wrapper = await mountView()

      expect(wrapper.text()).toContain(i18n.global.t('activities.notFound.title'))
      expect(apiFetch).not.toHaveBeenCalled()
    },
  )

  it('requests the legs once on a leg page, as the parent detail carries them', async () => {
    const parentId = activityUuid(1)
    const legId = activityUuid(2)
    const legs = [makeActivitySummary({ id: legId, parentActivityId: parentId })]
    vi.mocked(fetchActivityDetail).mockImplementation(async (id) => {
      const detail: ActivityDetail = {
        activity:
          id === legId
            ? makeActivity({ id: legId, parentActivityId: parentId })
            : makeActivity({ id: parentId, activityType: 'multisport' }),
        laps: [],
        sets: [],
        workoutSteps: [],
        legs: id === parentId ? legs : null,
        owner: null,
        originalFileFormat: null,
      }
      return detail
    })
    vi.mocked(fetchActivityLegs).mockResolvedValue(legs)
    route.params = { id: legId }

    await mountView()

    expect(fetchActivityLegs).not.toHaveBeenCalled()
  })
})
