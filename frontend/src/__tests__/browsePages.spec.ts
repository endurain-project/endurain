import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { type Component, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import i18n from '@/i18n'
import { ErrorState } from '@/components/ui/error-state'
import { PageHeader } from '@/components/ui/page-header'
import ActivitiesView from '@/features/activities/views/ActivitiesView.vue'
import ActivityDetailView from '@/features/activities/views/ActivityDetailView.vue'
import GlobalMapView from '@/features/activities/views/GlobalMapView.vue'
import CalendarView from '@/features/calendar/views/CalendarView.vue'
import GearDetailView from '@/features/gears/views/GearDetailView.vue'
import HeatmapView from '@/features/heatmap/views/HeatmapView.vue'
import UserDistanceStats from '@/features/home/components/UserDistanceStats.vue'
import UserGoalResults from '@/features/home/components/UserGoalResults.vue'
import HomeView from '@/features/home/views/HomeView.vue'
import NotificationsView from '@/features/notifications/views/NotificationsView.vue'
import SearchView from '@/features/search/views/SearchView.vue'
import SummaryView from '@/features/summary/views/SummaryView.vue'
import UserProfileView from '@/features/users/views/UserProfileView.vue'
import { apiFetch, HttpError } from '@/services/http'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

vi.mock('@/features/auth/composables/useCurrentUser', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/auth/composables/useCurrentUser')>()),
  useCurrentUser: () => ({ data: ref({ id: ID, units: 'metric' }) }),
}))

enableAutoUnmount(afterEach)

const t = i18n.global.t
const ID = '00000000-0000-4000-8000-000000000011'

/** A map that reports the area it shows once mounted, which the heatmap waits for. */
const HeatmapMap = {
  emits: ['viewport-change'],
  mounted(this: { $emit: (event: string, value: unknown) => void }) {
    this.$emit('viewport-change', { south: 40, west: -9, north: 42, east: -7, zoom: 8 })
  },
  template: '<div />',
}

async function mountPage(component: Component, query: Record<string, string> = {}) {
  const page = { template: '<div />' }
  const names = ['activity', 'user', 'home', 'activities', 'settings-gears', 'gear']
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/page/:id', name: 'page', component: page },
      ...names.map((name) => ({ path: `/${name}/:id?`, name, component: page })),
    ],
  })
  await router.push({ name: 'page', params: { id: ID }, query })
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 0 } },
  })
  const wrapper = mount(component, {
    global: {
      plugins: [i18n, authedPinia(), router, [VueQueryPlugin, { queryClient }]],
      stubs: { HeatmapMap, GlobalMapCanvas: true },
    },
  })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

describe('browsing pages', () => {
  it.each([
    ['activities.list.title', ActivitiesView],
    ['search.title', SearchView],
    ['activities.heatmap.title', HeatmapView],
    ['activities.globalMap.title', GlobalMapView],
    ['notifications.title', NotificationsView],
    ['summary.title', SummaryView],
    ['calendar.title', CalendarView],
  ])('%s starts with the page header', async (title, view) => {
    vi.mocked(apiFetch).mockReturnValue(new Promise(() => {}))
    const wrapper = await mountPage(view)

    expect(wrapper.getComponent(PageHeader).props('title')).toBe(t(title))
    expect(wrapper.findAll('h1')).toHaveLength(1)
  })

  it.each([
    ['activities', ActivitiesView],
    ['heatmap', HeatmapView],
    ['global map', GlobalMapView],
    ['notifications', NotificationsView],
    ['gear', GearDetailView],
    ['activity', ActivityDetailView],
    ['summary', SummaryView],
    ['calendar', CalendarView],
    ['home', HomeView],
    ['profile', UserProfileView],
  ])('%s shows a failed read inside a card, with a retry', async (_name, view) => {
    vi.mocked(apiFetch).mockRejectedValue(new HttpError(400, 'Bad request'))
    const wrapper = await mountPage(view)
    await vi.waitFor(() => expect(wrapper.findComponent(ErrorState).exists()).toBe(true))

    for (const error of wrapper.findAllComponents(ErrorState)) {
      expect(error.element.closest('[data-slot="card"]')).not.toBeNull()
      expect(error.find('button').exists()).toBe(true)
    }
    const calls = vi.mocked(apiFetch).mock.calls.length
    await wrapper.getComponent(ErrorState).get('button').trigger('click')
    await flushPromises()
    expect(vi.mocked(apiFetch).mock.calls.length).toBeGreaterThan(calls)
  })

  it('names the home page for a screen reader', async () => {
    vi.mocked(apiFetch).mockReturnValue(new Promise(() => {}))
    const wrapper = await mountPage(HomeView)

    expect(wrapper.findAll('h1').map((heading) => heading.text())).toEqual([t('nav.home')])
  })

  it('does not say there are no goals or no activity when they fail to load', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new HttpError(400, 'Bad request'))
    const wrapper = await mountPage(HomeView)
    await vi.waitFor(() => expect(wrapper.findComponent(ErrorState).exists()).toBe(true))

    expect(wrapper.text()).not.toContain(t('home.goals.empty.title'))
    expect(wrapper.text()).not.toContain(t('home.stats.empty'))
  })

  it.each([
    ['goals', UserGoalResults],
    ['stats', UserDistanceStats],
  ])('reads the %s of the home page again on retry', async (_name, card) => {
    vi.mocked(apiFetch).mockRejectedValue(new HttpError(400, 'Bad request'))
    const wrapper = await mountPage(HomeView)
    await vi.waitFor(() =>
      expect(wrapper.getComponent(card).findComponent(ErrorState).exists()).toBe(true),
    )
    vi.mocked(apiFetch).mockClear()

    await wrapper.getComponent(card).getComponent(ErrorState).get('button').trigger('click')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalled()
  })

  it('keeps the space between the parts of the notifications page', async () => {
    vi.mocked(apiFetch).mockReturnValue(new Promise(() => {}))

    expect((await mountPage(NotificationsView)).classes()).toContain('gap-3')
  })

  it('shows an icon on the button that clears the activity filters', async () => {
    vi.mocked(apiFetch).mockReturnValue(new Promise(() => {}))
    const wrapper = await mountPage(ActivitiesView, { startDate: '2026-01-01' })

    const clear = wrapper
      .findAll('button')
      .find((button) => button.text() === t('activities.list.filters.clear'))
    expect(clear?.find('svg').exists()).toBe(true)
  })
})
