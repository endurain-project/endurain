import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref, type Component } from 'vue'

import type { ActivitySummary } from '@/features/activities/types'

import ActivitiesView from '@/features/activities/views/ActivitiesView.vue'
import SummaryView from '@/features/summary/views/SummaryView.vue'
import i18n from '@/i18n'

import { makeActivitySummary, userUuid } from './fixtures/activity'

const t = i18n.global.t
const OWNER_ID = userUuid(7)

const mocks = vi.hoisted(() => ({ activities: [] as unknown[] }))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRoute: () => ({ query: {} }),
  useRouter: () => ({ replace: () => Promise.resolve() }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ id: OWNER_ID, units: 'metric' }) }),
}))
vi.mock('@/features/config/composables/useRecordsPerPage', () => ({
  useRecordsPerPage: () => ({ recordsPerPage: ref(25) }),
}))
vi.mock('@/features/activities/composables/useActivities', () => ({
  useUserActivitiesQuery: () => ({
    data: ref({ records: mocks.activities, total: mocks.activities.length }),
    isPending: ref(false),
    isError: ref(false),
  }),
  useUserActivityTypesQuery: () => ({ data: ref([]) }),
}))
vi.mock('@/features/streaks/composables/useStreaks', () => ({
  useMyWeeklyStreakQuery: () => ({
    data: ref(undefined),
    isError: ref(false),
  }),
}))
vi.mock('@/features/summary/composables/useSummary', () => ({
  useActivitySummaryQuery: () => ({
    data: ref(undefined),
    isPending: ref(true),
    isError: ref(false),
  }),
}))

/** Mounts a page whose activity list holds one activity with the given likes and comments. */
function mountPage(page: Component, social: ActivitySummary['social']) {
  mocks.activities = [makeActivitySummary({ userId: OWNER_ID, social })]
  return mount(page, {
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: { RouterLink: { props: ['to'], template: '<a><slot /></a>' } },
    },
  })
}

describe.each<[string, Component]>([
  ['activities page', ActivitiesView],
  ['summary page', SummaryView],
])('the activity list of the %s', (_name, page) => {
  it('shows the like and comment counts of an activity', () => {
    const wrapper = mountPage(page, {
      likeCount: 4,
      commentCount: 2,
      viewerLikeId: null,
      isLikeListVisible: false,
      recentLikers: [],
    })

    expect(wrapper.findAll('[data-testid="activity-social-bar"]')).toHaveLength(1)
    expect(wrapper.text()).toContain(t('activities.social.likeCount', { count: 4 }))
    expect(wrapper.text()).toContain(t('activities.social.commentCount', { count: 2 }))
  })

  it('shows no social summary for an activity that carries none', () => {
    const wrapper = mountPage(page, null)

    expect(wrapper.text()).toContain(makeActivitySummary().name)
    expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
  })
})
