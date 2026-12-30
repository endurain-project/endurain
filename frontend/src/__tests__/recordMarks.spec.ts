import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { Schemas } from '@/types'

import ActivityGallery from '@/features/activities/components/ActivityGallery.vue'
import ActivityListItem from '@/features/activities/components/ActivityListItem.vue'
import NotificationItem from '@/features/notifications/components/NotificationItem.vue'
import { mapActivityRecord } from '@/features/activities/services/bestEfforts'
import { ACTIVITY_METRIC_COLUMNS } from '@/features/activities/utils/activityListColumns'
import { thumbnailOffsets } from '@/features/activities/utils/records'
import i18n from '@/i18n'
import { apiFetch } from '@/services/http'
import { activityUuid, makeActivitySummary, userUuid } from './fixtures/activity'
import { makeActivityRecordDto } from './fixtures/bestEfforts'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal<typeof import('vue-router')>()),
  useRouter: () => ({ hasRoute: () => true }),
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: { value: true } }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))

const record = (overrides: Partial<Schemas['ActivityRecordEmbedded']> = {}) =>
  mapActivityRecord(makeActivityRecordDto(overrides))

describe('the mark on a map thumbnail', () => {
  async function mountThumbnail(thumbnailRecord?: ReturnType<typeof record>) {
    vi.mocked(apiFetch).mockResolvedValue([])
    const wrapper = mount(ActivityGallery, {
      props: { activityId: activityUuid(1), thumbnailUrl: '/thumbnail.webp', thumbnailRecord },
      global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
    })
    await flushPromises()
    return wrapper
  }

  it.each([
    [1, 'lucide-trophy'],
    [2, 'lucide-medal'],
  ])('shows place %i with its own icon', async (rank_when_set, icon) => {
    const wrapper = await mountThumbnail(
      record({ rank_when_set, thumbnail_position: { x: 0.25, y: 0.5 } }),
    )

    const pin = wrapper.get('[data-testid="record-pin"]')
    expect(pin.find(`.${icon}`).exists()).toBe(true)
    expect(pin.attributes('aria-hidden')).toBe('true')
  })

  it('is left out without a record or without a place for it', async () => {
    for (const none of [undefined, record({ thumbnail_position: null })]) {
      const wrapper = await mountThumbnail(none)

      expect(wrapper.find('img').exists()).toBe(true)
      expect(wrapper.find('[data-testid="record-pin"]').exists()).toBe(false)
    }
  })

  it('follows the crop of the image, which is centred and three times as wide as high', () => {
    expect(thumbnailOffsets({ x: 0.25, y: 0.75 })).toEqual({
      left: 'calc(50% + -0.25 * max(100cqw, 300cqh))',
      top: 'calc(50% + 0.25 * max(100cqh, calc(100cqw / 3)))',
    })
  })
})

describe('the mark in an activity list', () => {
  const mountRow = (personalRecords: ReturnType<typeof record>[]) =>
    mount(ActivityListItem, {
      props: {
        activity: makeActivitySummary({ personalRecords }),
        units: 'metric',
        columns: ACTIVITY_METRIC_COLUMNS,
      },
      global: { plugins: [i18n], stubs: { RouterLink: RouterLinkStub } },
    })

  it('names the place that says the most', () => {
    const wrapper = mountRow([record(), record({ record_type: 'run_1k', rank_when_set: 2 })])

    const mark = wrapper.get('[title="Personal record · 5 km"]')
    expect(mark.text()).toBe('Personal record · 5 km')
    expect(mark.findAll('svg')).toHaveLength(1)
  })

  it('is left out of an activity that took no place', () => {
    expect(mountRow([]).find('.lucide-trophy, .lucide-medal').exists()).toBe(false)
  })
})

describe('the notification of a new record', () => {
  it.each([
    [1, 'Your best so far: 5 km'],
    [3, 'Your best so far: 5 km (+2)'],
  ])('names the record, and how many more of %i there are', (record_count, body) => {
    const wrapper = mount(NotificationItem, {
      props: {
        notification: {
          id: 'notification',
          userId: userUuid(1),
          read: false,
          createdAt: '2026-03-05T12:00:00Z',
          type: 'personal_record',
          options: { activity_id: activityUuid(1), record_type: 'run_5k', record_count },
        },
      },
      global: { plugins: [i18n], stubs: { RouterLink: RouterLinkStub } },
    })

    expect(wrapper.text()).toContain('New personal record')
    expect(wrapper.get('.text-body').text()).toBe(body)
    expect(wrapper.getComponent(RouterLinkStub).props('to')).toEqual({
      name: 'activity',
      params: { id: activityUuid(1) },
      hash: '#best-efforts',
    })
  })
})
