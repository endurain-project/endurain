import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { type Component } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'

import i18n from '@/i18n'
import { ErrorState } from '@/components/ui/error-state'
import { PageHeader } from '@/components/ui/page-header'
import { SectionCard } from '@/components/ui/section-card'
import HealthDashboardView from '@/features/health/views/HealthDashboardView.vue'
import HealthFastingView from '@/features/health/views/HealthFastingView.vue'
import HealthHrvView from '@/features/health/views/HealthHrvView.vue'
import HealthPoopView from '@/features/health/views/HealthPoopView.vue'
import HealthRestingHeartRateView from '@/features/health/views/HealthRestingHeartRateView.vue'
import HealthSleepView from '@/features/health/views/HealthSleepView.vue'
import HealthSourcesView from '@/features/health/views/HealthSourcesView.vue'
import HealthStepsView from '@/features/health/views/HealthStepsView.vue'
import HealthView from '@/features/health/views/HealthView.vue'
import HealthWaterView from '@/features/health/views/HealthWaterView.vue'
import HealthWeightView from '@/features/health/views/HealthWeightView.vue'
import TrainingDashboardView from '@/features/training/views/TrainingDashboardView.vue'
import TrainingLoadView from '@/features/training/views/TrainingLoadView.vue'
import TrainingThresholdsView from '@/features/training/views/TrainingThresholdsView.vue'
import TrainingView from '@/features/training/views/TrainingView.vue'
import TrainingZonesView from '@/features/training/views/TrainingZonesView.vue'
import { apiFetch } from '@/services/http'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/composables/useChartProvider', () => ({
  useChartProvider: () => ({ isAvailable: true }),
}))
vi.mock('@/composables/useMetricChart', () => ({ useMetricChart: vi.fn<() => void>() }))

enableAutoUnmount(afterEach)

const t = i18n.global.t

async function mountPage(component: Component) {
  const page = { template: '<div />' }
  const names = ['training-load', 'training-thresholds', 'activity']
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      ...names.map((name) => ({ path: `/${name}/:id?`, name, component: page })),
      { path: '/:path(.*)*', component: page },
    ],
  })
  await router.push('/')
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(component, {
    global: {
      plugins: [i18n, authedPinia(), router, [VueQueryPlugin, { queryClient }]],
      stubs: { SectionNav: true, RouterLink: true },
    },
  })
  await flushPromises()
  return wrapper
}

const never = () => new Promise<never>(() => {})

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

/** The Health pages of one metric with a chart, by the key of their texts. */
const chartPages = {
  steps: HealthStepsView,
  sleep: HealthSleepView,
  weight: HealthWeightView,
  water: HealthWaterView,
  poop: HealthPoopView,
  hrv: HealthHrvView,
  rhr: HealthRestingHeartRateView,
}

describe('health and training pages', () => {
  const pages = {
    'health.dashboard.title': HealthDashboardView,
    'health.fasting.title': HealthFastingView,
    'health.sources.title': HealthSourcesView,
    ...Object.fromEntries(
      Object.entries(chartPages).map(([key, view]) => [`health.${key}.title`, view]),
    ),
    'training.nav.dashboard': TrainingDashboardView,
    'training.load.title': TrainingLoadView,
    'training.thresholdsTitle': TrainingThresholdsView,
    'training.zones.title': TrainingZonesView,
  }

  it.each(Object.entries(pages))('%s starts with the page header', async (title, view) => {
    vi.mocked(apiFetch).mockImplementation(never)
    const wrapper = await mountPage(view)

    expect(wrapper.getComponent(PageHeader).props('title')).toBe(t(title))
    expect(wrapper.findAll('h1')).toHaveLength(1)
  })

  it.each([
    ['health.title', HealthView],
    ['training.title', TrainingView],
  ])('%s leaves the only h1 to the page inside the layout', async (title, view) => {
    const wrapper = await mountPage(view)

    expect(wrapper.text()).toContain(t(title))
    expect(wrapper.find('h1').exists()).toBe(false)
  })

  it.each(Object.entries(pages))(
    '%s shows a failed read inside a card, with a retry',
    async (_title, view) => {
      vi.mocked(apiFetch).mockRejectedValue(new Error('down'))
      const wrapper = await mountPage(view)

      const errors = wrapper.findAllComponents(ErrorState)
      expect(errors.length).toBeGreaterThan(0)
      for (const error of errors) {
        expect(error.element.closest('[data-slot="card"]')).not.toBeNull()
        expect(error.find('button').exists()).toBe(true)
      }
    },
  )

  it.each([
    ['health.steps', 'logButton', HealthStepsView],
    ['health.sleep', 'logButton', HealthSleepView],
    ['health.weight', 'logButton', HealthWeightView],
    ['health.water', 'logButton', HealthWaterView],
    ['health.poop', 'logButton', HealthPoopView],
    ['health.fasting', 'startButton', HealthFastingView],
  ])('%s has its actions in the page header', async (key, action, view) => {
    vi.mocked(apiFetch).mockImplementation(never)
    const header = (await mountPage(view)).getComponent(PageHeader)

    const labels = header.findAll('button').map((button) => button.text())
    expect(labels).toEqual([t(`${key}.targetButton`), t(`${key}.${action}`)])
  })

  it('keeps the range of the training load with the charts, not in the page header', async () => {
    vi.mocked(apiFetch).mockImplementation(never)
    const wrapper = await mountPage(TrainingLoadView)

    expect(wrapper.find('[data-testid="load-range"]').exists()).toBe(true)
    expect(wrapper.getComponent(PageHeader).find('[data-testid="load-range"]').exists()).toBe(false)
  })
})

describe('health charts', () => {
  /** The card of the page's chart, by its title. */
  function chartCard(wrapper: Awaited<ReturnType<typeof mountPage>>, key: string) {
    return wrapper
      .findAllComponents(SectionCard)
      .find((card) => card.props('title') === t(`health.${key}.chartTitle`))
  }

  it.each(Object.entries(chartPages))(
    '%s keeps the chart title while it loads',
    async (key, view) => {
      vi.mocked(apiFetch).mockImplementation(never)
      const card = chartCard(await mountPage(view), key)

      expect(card?.find('[aria-busy="true"]').exists()).toBe(true)
    },
  )

  it.each(Object.entries(chartPages))('%s retries a chart that failed', async (key, view) => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('down'))
    const wrapper = await mountPage(view)
    const error = chartCard(wrapper, key)?.findComponent(ErrorState)
    expect(error?.props('title')).toBe(t('health.chartError'))

    vi.mocked(apiFetch).mockClear()
    vi.mocked(apiFetch).mockResolvedValue({
      bucket: 'day',
      points: [{ date: '2026-06-25', value: 5 }],
    })
    await error!.get('button').trigger('click')
    await flushPromises()

    const paths = vi.mocked(apiFetch).mock.calls.map(([path]) => path)
    expect(paths.filter((path) => path.includes('/chart'))).toHaveLength(1)
    const card = chartCard(wrapper, key)
    expect(card?.exists()).toBe(true)
    expect(card?.findComponent(ErrorState).exists()).toBe(false)
  })
})
