import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { ActivityDetail } from '@/features/activities/types'
import { fetchActivityDetail, fetchActivityLegs } from '@/features/activities/services/activities'
import { makeActivity, makeActivitySummary, activityUuid } from './fixtures/activity'

import { fetchComments } from '@/features/activitySocial/services/activitySocial'
import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import ActivityDetailView from '@/features/activities/views/ActivityDetailView.vue'

const { route } = vi.hoisted(() => ({
  route: { params: {} as Record<string, unknown>, hash: '' },
}))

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
vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  fetchComments: vi.fn<typeof fetchComments>(),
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
  describe('chart axis', () => {
    /** The streams answer: a heart rate over three samples, with the distance channel given. */
    function streams(distance: (number | null)[] | null) {
      return {
        offsets_ms: [0, 1000, 2000],
        latitude: null,
        longitude: null,
        elevation: null,
        heart_rate: [120, 130, 140],
        power: null,
        cadence: null,
        speed: null,
        pace: null,
        temperature: null,
        distance,
        heart_rate_zones: null,
      }
    }

    async function mountWithStreams(distance: (number | null)[] | null) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id }),
        laps: [],
        sets: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
      })
      vi.mocked(apiFetch).mockImplementation((async (path: string) =>
        path.split('?')[0]?.endsWith('/streams') ? streams(distance) : []) as never)
      route.params = { id }
      return mountView()
    }

    beforeEach(() => {
      localStorage.clear()
    })

    it('offers distance and time when the streams carry a distance', async () => {
      const wrapper = await mountWithStreams([0, 5, 10])

      const basis = wrapper.find('[data-testid="chart-basis"]')
      expect(basis.exists()).toBe(true)
      expect(basis.text()).toContain(i18n.global.t('activities.streams.basisDistance'))
      expect(basis.text()).toContain(i18n.global.t('activities.streams.basisTime'))
    })

    it('charts against time with no switch when the streams carry no distance', async () => {
      const wrapper = await mountWithStreams(null)

      expect(wrapper.text()).toContain(i18n.global.t('activities.streams.heartRate'))
      expect(wrapper.find('[data-testid="chart-basis"]').exists()).toBe(false)
    })
  })

  describe('social', () => {
    const social = {
      likeCount: 1,
      commentCount: 2,
      viewerLikeId: null,
      isLikeListVisible: false,
      recentLikers: [],
    }

    async function mountWithSocial(value: typeof social | null) {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, social: value }),
        laps: [],
        sets: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
      })
      vi.mocked(fetchComments).mockResolvedValue({ items: [], nextCursor: null, users: new Map() })
      route.params = { id }
      return mountView()
    }

    beforeEach(() => {
      route.hash = ''
    })

    afterEach(() => {
      document.body.innerHTML = ''
    })

    it('shows the social bar without inline comments when the viewer gets social data', async () => {
      const wrapper = await mountWithSocial(social)

      expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(true)
      expect(wrapper.find('#comments').exists()).toBe(false)
      expect(fetchComments).not.toHaveBeenCalled()
    })

    it('opens the comments dialog when reached through a #comments link', async () => {
      route.hash = '#comments'

      await mountWithSocial(social)
      await flushPromises()

      expect(
        document.body
          .querySelector('[role="dialog"] [role="tab"][aria-selected="true"]')
          ?.textContent?.trim(),
      ).toBe(i18n.global.t('activities.social.dialog.commentsTab', { count: 2 }))
    })

    it('shows no social bar when the viewer gets no social data', async () => {
      const wrapper = await mountWithSocial(null)

      expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
    })
  })
})
