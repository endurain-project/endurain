import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { WeeklyStreakDto } from '@/features/streaks/types'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import UserProfileView from '@/features/users/views/UserProfileView.vue'
import { activityUuid } from './fixtures/activity'
import { authedPinia } from './fixtures/authedPinia'
import { streakDto } from './fixtures/streak'

const { OWN_ID, route } = vi.hoisted(() => ({
  OWN_ID: '5f1c9a2e-7b3d-4e8a-9c1f-0a2b3c4d5e6f',
  route: { params: {} as Record<string, unknown>, query: {} as Record<string, unknown> },
}))

vi.mock('vue-router', () => ({
  RouterLink: { template: '<a><slot /></a>' },
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ id: OWN_ID }) }),
}))
vi.mock('@/features/activities/composables/useActivityDetail', () => ({
  useDisplayUnits: () => ref('metric'),
}))

describe('UserProfileView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows the not-found state without a request when the id is not a UUID', async () => {
    route.params = { id: '5' }

    const wrapper = mount(UserProfileView, {
      global: {
        plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]],
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('userProfile.notFound.title'))
    expect(apiFetch).not.toHaveBeenCalled()
  })

  describe('weekly streak', () => {
    const OTHER_ID = '6a2d0b3f-8c4e-4f9b-8d20-1b3c4d5e6f70'

    async function mountWithStreak(userId: string, streak: WeeklyStreakDto | null) {
      route.params = { id: userId }
      vi.mocked(apiFetch).mockImplementation((async (path: string) =>
        path.includes('/overview')
          ? {
              user: { id: userId, name: 'Someone', username: 'someone' },
              week_stats: {},
              month_stats: {},
              month_activity_count: 0,
              streak,
            }
          : { items: [], total: 0 }) as never)
      const wrapper = mount(UserProfileView, {
        global: {
          plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]],
        },
      })
      await flushPromises()
      return wrapper
    }

    it('shows the streak another user shares, without telling the viewer to keep it', async () => {
      const wrapper = await mountWithStreak(OTHER_ID, streakDto({ is_at_risk: true }))

      expect(wrapper.find('[data-testid="streak-current"]').text()).toBe('5 weeks')
      expect(wrapper.find('[data-testid="streak-at-risk"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('has the name of the user as the title of the page', async () => {
      const wrapper = await mountWithStreak(OTHER_ID, null)

      expect(wrapper.findAll('h1').map((heading) => heading.text())).toEqual(['Someone'])
      wrapper.unmount()
    })

    it('shows no streak when its owner does not share it', async () => {
      const wrapper = await mountWithStreak(OTHER_ID, null)

      expect(wrapper.find('[data-testid="weekly-streak"]').exists()).toBe(false)
      wrapper.unmount()
    })

    it('tells the owner when their streak is at risk', async () => {
      const wrapper = await mountWithStreak(OWN_ID, streakDto({ is_at_risk: true }))

      expect(wrapper.find('[data-testid="streak-at-risk"]').exists()).toBe(true)
      wrapper.unmount()
    })
  })

  describe('records tab', () => {
    const OTHER_ID = '6a2d0b3f-8c4e-4f9b-8d20-1b3c4d5e6f70'

    async function mountProfile(userId: string) {
      route.params = { id: userId }
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        if (path.includes('/overview')) {
          return {
            user: { id: userId, name: 'Someone', username: 'someone' },
            week_stats: {},
            month_stats: {},
            month_activity_count: 0,
          }
        }
        if (path.includes('/records')) {
          return { records: [] }
        }
        return { items: [], total: 0 }
      }) as never)
      const wrapper = mount(UserProfileView, {
        global: {
          plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]],
        },
      })
      await flushPromises()
      return wrapper
    }

    const recordRequests = () =>
      vi
        .mocked(apiFetch)
        .mock.calls.map(([path]) => String(path))
        .filter((path) => path.includes('/records'))

    afterEach(() => {
      route.query = {}
    })

    it.each([
      [OWN_ID, 'No records yet'],
      [OTHER_ID, 'No records to show'],
    ])('reads the records of %s only once the tab is opened', async (userId, empty) => {
      const wrapper = await mountProfile(userId)
      const tab = wrapper.findAll('[role="tab"]').find((trigger) => trigger.text() === 'Records')!
      expect(recordRequests()).toEqual([])

      await tab.trigger('mousedown', { button: 0 })
      await flushPromises()

      expect(recordRequests()).toEqual([`/users/${userId}/records?sport=run`])
      expect(wrapper.text()).toContain(empty)
      wrapper.unmount()
    })

    it('opens on the records tab the link names', async () => {
      route.query = { tab: 'records' }

      const wrapper = await mountProfile(OWN_ID)

      expect(recordRequests()).toEqual([`/users/${OWN_ID}/records?sport=run`])
      wrapper.unmount()
    })
  })

  describe('week browser', () => {
    /** The activities of the period, two pages of one, and the page the viewer asks for next. */
    function mountHistory(answerSecondPage: () => unknown) {
      route.params = { id: OWN_ID }
      vi.mocked(apiFetch).mockImplementation((async (path: string) => {
        if (path.includes('/overview')) {
          return {
            user: { id: OWN_ID, name: 'Own', username: 'own' },
            week_stats: {},
            month_stats: {},
            month_activity_count: 0,
          }
        }
        const params = new URLSearchParams(path.split('?')[1])
        if (path.startsWith(`/users/${OWN_ID}/activities?`) && !params.has('start_date')) {
          return params.get('page_number') === '1'
            ? { items: [activityOf(1)], total: 2, page: 1, num_records: 1, next: 2 }
            : answerSecondPage()
        }
        return { items: [], total: 0, next: null }
      }) as never)
      return mount(UserProfileView, {
        global: {
          plugins: [
            i18n,
            authedPinia(),
            [
              VueQueryPlugin,
              { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
            ],
          ],
          stubs: {
            HomeActivityCard: {
              props: ['activity'],
              template: '<article>{{ activity.name }}</article>',
            },
          },
        },
      })
    }

    const activityOf = (number: number) => ({
      id: activityUuid(number),
      user_id: OWN_ID,
      name: `Ride ${number}`,
      activity_type: 'ride',
      start_time: '2020-01-01T10:00:00Z',
      end_time: '2020-01-01T11:00:00Z',
    })

    const buttonNamed = (wrapper: ReturnType<typeof mountHistory>, name: string) =>
      wrapper.findAll('button').find((button) => button.text() === name)

    const cards = (wrapper: ReturnType<typeof mountHistory>) =>
      wrapper.findAll('article').map((card) => card.text())

    async function openOldest(answerSecondPage: () => unknown) {
      const wrapper = mountHistory(answerSecondPage)
      await flushPromises()
      await buttonNamed(wrapper, i18n.global.t('userProfile.activities.oneYearAgo'))!.trigger(
        'click',
      )
      await flushPromises()
      return wrapper
    }

    it('reaches the activities past the first page of the oldest period', async () => {
      const wrapper = await openOldest(() => ({
        items: [activityOf(2)],
        total: 2,
        page: 2,
        num_records: 1,
        next: null,
      }))
      expect(cards(wrapper)).toEqual(['Ride 1'])

      await buttonNamed(wrapper, i18n.global.t('app.loadMore'))!.trigger('click')
      await flushPromises()

      expect(cards(wrapper)).toEqual(['Ride 1', 'Ride 2'])
      expect(buttonNamed(wrapper, i18n.global.t('app.loadMore'))).toBeUndefined()
      wrapper.unmount()
    })

    it('keeps the activities it has when a further page fails, and can ask again', async () => {
      const wrapper = await openOldest(() => {
        throw new Error('offline')
      })

      await buttonNamed(wrapper, i18n.global.t('app.loadMore'))!.trigger('click')
      await flushPromises()

      expect(cards(wrapper)).toEqual(['Ride 1'])
      expect(buttonNamed(wrapper, i18n.global.t('app.loadMore'))).toBeDefined()
      wrapper.unmount()
    })
  })

  it('treats an upper-case route id equal to the own id as the own profile', async () => {
    route.params = { id: OWN_ID.toUpperCase() }
    vi.mocked(apiFetch).mockImplementation((path) =>
      Promise.resolve(
        String(path).includes('/overview')
          ? {
              user: { id: OWN_ID, name: 'Own', username: 'own' },
              week_stats: {},
              month_stats: {},
              month_activity_count: 0,
            }
          : { items: [], total: 0 },
      ),
    )

    const wrapper = mount(UserProfileView, {
      global: {
        plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]],
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('userProfile.editProfile'))
    expect(vi.mocked(apiFetch).mock.calls[0]![0]).toContain(`/users/${OWN_ID}/`)
  })
})
