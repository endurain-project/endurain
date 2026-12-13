import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { ActivityDetail } from '@/features/activities/types'
import {
  fetchActivityDetail,
  fetchActivityLegs,
  fetchActivitySets,
  fetchActivityStreams,
  fetchActivityWorkoutSteps,
} from '@/features/activities/services/activities'
import { makeActivity, makeActivitySummary, activityUuid, userUuid } from './fixtures/activity'

import { fetchComments } from '@/features/activitySocial/services/activitySocial'
import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import ActivityDetailView from '@/features/activities/views/ActivityDetailView.vue'

const { route, viewer } = vi.hoisted(() => ({
  route: { params: {} as Record<string, unknown> },
  viewer: { current: null as { id: string; name: string; avatarUrl: null } | null },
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
  fetchActivityStreams: vi.fn<typeof fetchActivityStreams>(),
  fetchActivityWorkoutSteps: vi.fn<typeof fetchActivityWorkoutSteps>(),
  fetchActivitySets: vi.fn<typeof fetchActivitySets>(),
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
  useCurrentUser: () => ({ data: ref(viewer.current) }),
}))

async function mountView(stubs: Record<string, boolean> = {}) {
  const wrapper = mount(ActivityDetailView, {
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]], stubs },
  })
  await flushPromises()
  return wrapper
}

describe('ActivityDetailView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    vi.mocked(fetchActivityDetail).mockReset()
    vi.mocked(fetchActivityLegs).mockReset()
    viewer.current = null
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

    it('shows the social bar and the comments card when the viewer gets social data', async () => {
      const wrapper = await mountWithSocial(social)

      expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(true)
      expect(wrapper.find('#comments').exists()).toBe(true)
    })

    it('shows neither when the viewer gets no social data', async () => {
      const wrapper = await mountWithSocial(null)

      expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
      expect(wrapper.find('#comments').exists()).toBe(false)
    })
  })

  describe('block order', () => {
    const BLOCKS = {
      ActivityGallery: true,
      ActivityMetricsGrid: true,
      ActivityLegsTable: true,
      ActivityLapsTable: true,
      ActivityHrZones: true,
      ActivityStreamChart: true,
      ActivityGearCard: true,
    }
    const selector = Object.keys(BLOCKS)
      .map((name) => `${name.replace(/(?!^)([A-Z])/g, '-$1').toLowerCase()}-stub`)
      .join(', ')

    const LAP = {
      id: 'lap-1',
      totalDistance: 1000,
      totalElapsedTime: 300,
      totalTimerTime: 300,
      enhancedAvgPace: 0.3,
      enhancedAvgSpeed: null,
      totalAscent: null,
      avgHeartRate: 150,
      avgCadence: null,
      totalCycles: null,
      intensity: null,
    }

    function blockOrder(wrapper: Awaited<ReturnType<typeof mountView>>): string[] {
      return wrapper.findAll(selector).map((block) => block.element.tagName.toLowerCase())
    }

    beforeEach(() => {
      viewer.current = { id: userUuid(7), name: 'Owner', avatarUrl: null }
      vi.mocked(fetchActivityStreams).mockResolvedValue({
        offsetsMs: [0, 1000, 2000],
        latitude: null,
        longitude: null,
        elevation: null,
        heartRate: [140, 150, 160],
        power: null,
        cadence: null,
        speed: null,
        pace: null,
        temperature: null,
        hrZones: [{ zone: 1, percent: 100, hrRange: '140 - 160', timeSeconds: 2 }],
      })
      vi.mocked(fetchActivityWorkoutSteps).mockResolvedValue([])
      vi.mocked(fetchActivitySets).mockResolvedValue([])
    })

    it('shows the gallery, metrics, laps, HR zones, stream charts and, last, the gear card', async () => {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id }),
        laps: [LAP],
        sets: [],
        workoutSteps: [],
        legs: null,
        owner: null,
        originalFileFormat: null,
      })
      route.params = { id }

      const wrapper = await mountView(BLOCKS)

      expect(blockOrder(wrapper)).toEqual([
        'activity-gallery-stub',
        'activity-metrics-grid-stub',
        'activity-laps-table-stub',
        'activity-hr-zones-stub',
        'activity-stream-chart-stub',
        'activity-gear-card-stub',
      ])
    })

    it('shows the legs of a multisport activity after its metrics', async () => {
      const id = activityUuid(1)
      vi.mocked(fetchActivityDetail).mockResolvedValue({
        activity: makeActivity({ id, activityType: 'multisport' }),
        laps: [],
        sets: [],
        workoutSteps: [],
        legs: [makeActivitySummary({ id: activityUuid(2), parentActivityId: id })],
        owner: null,
        originalFileFormat: null,
      })
      route.params = { id }

      const wrapper = await mountView(BLOCKS)

      expect(blockOrder(wrapper)).toEqual([
        'activity-gallery-stub',
        'activity-metrics-grid-stub',
        'activity-legs-table-stub',
      ])
    })
  })
})
