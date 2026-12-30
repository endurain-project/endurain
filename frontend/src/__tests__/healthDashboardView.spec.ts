import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { computed, nextTick, ref } from 'vue'
import { mount, RouterLinkStub } from '@vue/test-utils'

import type {
  HealthChartMetric,
  HealthChartSeries,
  HealthDashboard,
  HealthTargets,
  WaterEntry,
  WeightEntry,
} from '@/features/health/types'

import i18n from '@/i18n'
import HealthDashboardView from '@/features/health/views/HealthDashboardView.vue'
import HealthDashboardCard from '@/features/health/components/HealthDashboardCard.vue'

const dashboard = ref<HealthDashboard | undefined>()
const charts: Partial<Record<HealthChartMetric, HealthChartSeries>> = {}
const waterRecords = ref<WaterEntry[]>([])
const weightRecords = ref<WeightEntry[]>([])

vi.mock('@/features/health/composables/useHealth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/health/composables/useHealth')>()),
  useHealthDashboardQuery: () => ({
    data: dashboard,
    isPending: ref(false),
    isError: ref(false),
    refetch: vi.fn<() => void>(),
  }),
  useHealthChartQuery: (metric: HealthChartMetric) => ({ data: ref(charts[metric]) }),
  useWaterDaysQuery: () => ({
    data: computed(() => ({ records: [{ date: TODAY, records: waterRecords.value }], total: 1 })),
  }),
  useWeightDaysQuery: () => ({
    data: computed(() => ({ records: [{ date: TODAY, records: weightRecords.value }], total: 1 })),
  }),
}))
vi.mock('@/features/config/composables/useRecordsPerPage', () => ({
  useRecordsPerPage: () => ({ recordsPerPage: ref(25) }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ units: 'metric', weightUnits: 'metric' }) }),
}))

const TODAY = '2026-10-30'

const targets: HealthTargets = {
  id: '00000000-0000-4000-8000-000000000002',
  userId: '00000000-0000-4000-8000-000000000009',
  version: 1,
  sleepSeconds: 28800,
  steps: 10000,
  weightKg: null,
  fastingSeconds: null,
  waterMl: 2000,
  poopCount: null,
}

function stats(overrides: Partial<HealthDashboard> = {}): HealthDashboard {
  return {
    sleepSeconds: null,
    restingHeartRate: null,
    hrvStatus: null,
    overnightHrv: null,
    skinTempDeviation: null,
    weightKg: null,
    weightDate: null,
    bmi: null,
    steps: null,
    fasting: null,
    waterMl: null,
    poopCount: null,
    targets: null,
    ...overrides,
  }
}

function mountView() {
  return mount(HealthDashboardView, {
    global: {
      plugins: [i18n],
      stubs: {
        RouterLink: RouterLinkStub,
        HealthWaterFormDialog: true,
        HealthPoopFormDialog: true,
        HealthWeightFormDialog: true,
      },
    },
  })
}

function card(wrapper: ReturnType<typeof mountView>, titleKey: string) {
  return wrapper
    .findAllComponents(HealthDashboardCard)
    .find((found) => found.props('title') === i18n.global.t(titleKey))!
}

describe('HealthDashboardView', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(`${TODAY}T12:00:00`))
    dashboard.value = stats()
    for (const metric of Object.keys(charts) as HealthChartMetric[]) {
      delete charts[metric]
    }
    waterRecords.value = []
    weightRecords.value = []
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('groups the cards into recovery, body and daily habits', () => {
    const wrapper = mountView()

    const sections = wrapper.findAll('section')
    expect(sections.map((section) => section.get('h2').text())).toEqual([
      'Recovery',
      'Body',
      'Daily habits',
    ])
    expect(
      wrapper
        .findAllComponents(HealthDashboardCard)
        .map((found) => [
          found.element.closest('section')?.querySelector('h2')?.textContent?.trim(),
          found.props('zone'),
        ]),
    ).toEqual([
      ['Recovery', 'health-sleep'],
      ['Recovery', 'health-rhr'],
      ['Recovery', 'health-hrv'],
      ['Recovery', 'health-sleep'],
      ['Body', 'health-weight'],
      ['Body', 'health-weight'],
      ['Daily habits', 'health-steps'],
      ['Daily habits', 'health-water'],
      ['Daily habits', 'health-fasting'],
      ['Daily habits', 'health-poop'],
    ])
  })

  it('links each card title to its zone', () => {
    const wrapper = mountView()

    const steps = card(wrapper, 'health.dashboard.steps').getComponent(RouterLinkStub)
    expect(steps.props('to')).toEqual({ name: 'health-steps' })
    expect(steps.text()).toBe('Steps')
  })

  it('draws the last week of a metric, a day without a record left as a gap', () => {
    charts.steps = {
      bucket: 'day',
      points: [
        { date: '2026-10-24', value: 4000 },
        { date: '2026-10-29', value: 9000 },
        { date: TODAY, value: 6000 },
      ],
    }

    const wrapper = mountView()

    expect(card(wrapper, 'health.dashboard.steps').props('trend')).toEqual([
      4000,
      null,
      null,
      null,
      null,
      9000,
      6000,
    ])
    expect(card(wrapper, 'health.dashboard.steps').find('[data-testid="sparkline"]').exists()).toBe(
      true,
    )
    expect(card(wrapper, 'health.dashboard.sleep').find('[data-testid="sparkline"]').exists()).toBe(
      false,
    )
  })

  it('shows the overnight HRV with its status and last week, apart from the resting heart rate', () => {
    dashboard.value = stats({ restingHeartRate: 50, overnightHrv: 48.5, hrvStatus: 'BALANCED' })
    charts.hrv = { bucket: 'day', points: [{ date: TODAY, value: 48.5 }] }

    const wrapper = mountView()

    const hrv = card(wrapper, 'health.dashboard.overnightHrv')
    expect(hrv.props('value')).toBe('48.5 ms')
    expect(hrv.props('footerText')).toBe('Balanced')
    expect(hrv.props('trend')).toEqual([null, null, null, null, null, null, 48.5])
    expect(card(wrapper, 'health.dashboard.restingHeartRate').text()).not.toContain('Balanced')
  })

  it('shows the status of a night whose HRV value is not known', () => {
    dashboard.value = stats({ hrvStatus: 'LOW' })

    const hrv = card(mountView(), 'health.dashboard.overnightHrv')

    expect(hrv.text()).toContain('No data')
    expect(hrv.text()).toContain('Low')
  })

  it('shows the progress towards a target that builds up during the day, and an arrow otherwise', () => {
    dashboard.value = stats({ steps: 5000, sleepSeconds: 25200, targets })

    const wrapper = mountView()

    const bar = card(wrapper, 'health.dashboard.steps').get('[role="progressbar"]')
    expect(bar.attributes('aria-valuenow')).toBe('50')
    expect(card(wrapper, 'health.dashboard.steps').text()).toContain('10,000 steps')
    expect(card(wrapper, 'health.dashboard.sleep').find('[role="progressbar"]').exists()).toBe(
      false,
    )
    expect(card(wrapper, 'health.dashboard.sleep').props('arrowDirection')).toBe('down')
  })

  it('caps the progress at the target', () => {
    dashboard.value = stats({ waterMl: 3000, targets })

    const wrapper = mountView()

    expect(
      card(wrapper, 'health.dashboard.water')
        .get('[role="progressbar"]')
        .attributes('aria-valuenow'),
    ).toBe('100')
  })

  it('says how long ago the latest weight was measured, on the weight and the BMI', () => {
    dashboard.value = stats({ weightKg: 72.5, bmi: 23.1, weightDate: '2026-10-27' })

    const wrapper = mountView()

    expect(card(wrapper, 'health.dashboard.weight').props('subtitle')).toBe('Measured 3 days ago')
    expect(card(wrapper, 'health.dashboard.bmi').props('subtitle')).toBe('Measured 3 days ago')
  })

  it('logs water from its card when today has none', async () => {
    const wrapper = mountView()

    const button = wrapper.get('[data-testid="quick-water"]')
    expect(button.attributes('aria-label')).toBe('Log water')
    await button.trigger('click')

    const dialog = wrapper.getComponent({ name: 'HealthWaterFormDialog' })
    expect(dialog.props('open')).toBe(true)
    expect(dialog.props('entry')).toBeNull()
  })

  it('edits today’s water from its card when today has some, a day holding one record', async () => {
    const entry = {
      id: '00000000-0000-4000-8000-000000000003',
      userId: '00000000-0000-4000-8000-000000000009',
      version: 2,
      date: TODAY,
      amountMl: 1500,
      source: 'manual',
    } as WaterEntry
    waterRecords.value = [entry]

    const wrapper = mountView()

    const button = wrapper.get('[data-testid="quick-water"]')
    expect(button.attributes('aria-label')).toBe('Edit water entry')
    await button.trigger('click')

    expect(wrapper.getComponent({ name: 'HealthWaterFormDialog' }).props('entry')).toEqual(entry)
  })

  it('logs a new record when only another source has one for today', async () => {
    dashboard.value = stats({ waterMl: 900 })
    waterRecords.value = [{ id: 'garmin-water', amountMl: 900, source: 'garmin' } as WaterEntry]
    const wrapper = mountView()

    const button = wrapper.get('[data-testid="quick-water"]')
    expect(button.attributes('aria-label')).toBe('Log water')
    await button.trigger('click')

    expect(wrapper.getComponent({ name: 'HealthWaterFormDialog' }).props('entry')).toBeNull()
  })

  it('edits the entered record even when another source gives the value of the day', async () => {
    const entered = { id: 'entered', amountMl: 250, source: 'manual' } as WaterEntry
    waterRecords.value = [{ id: 'garmin', amountMl: 900, source: 'garmin' } as WaterEntry, entered]

    const wrapper = mountView()
    await wrapper.get('[data-testid="quick-water"]').trigger('click')

    expect(wrapper.getComponent({ name: 'HealthWaterFormDialog' }).props('entry')).toEqual(entered)
  })

  it.each([
    ['water', 'HealthWaterFormDialog', waterRecords],
    ['weight', 'HealthWeightFormDialog', weightRecords],
  ] as const)(
    'keeps the %s record the form was opened with when a newer copy arrives',
    async (action, dialog, records) => {
      const opened = { id: 'entered', version: 2, source: 'manual' }
      records.value = [opened as never]
      const wrapper = mountView()
      await wrapper.get(`[data-testid="quick-${action}"]`).trigger('click')

      records.value = [{ ...opened, version: 3 } as never]
      await nextTick()

      expect(wrapper.getComponent({ name: dialog }).props('entry')).toEqual(opened)
    },
  )

  it('offers a quick log only on water, bowel movements and weight', () => {
    const wrapper = mountView()

    expect(
      wrapper.findAll('[data-testid^="quick-"]').map((button) => button.attributes('data-testid')),
    ).toEqual(['quick-weight', 'quick-water', 'quick-poop'])
  })
})
