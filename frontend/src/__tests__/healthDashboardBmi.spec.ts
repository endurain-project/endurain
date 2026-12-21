import { describe, expect, it, vi } from 'vitest'

import { ref } from 'vue'
import { mount, RouterLinkStub } from '@vue/test-utils'

import type { HealthDashboard } from '@/features/health/types'

import i18n from '@/i18n'
import HealthDashboardView from '@/features/health/views/HealthDashboardView.vue'
import HealthDashboardCard from '@/features/health/components/HealthDashboardCard.vue'

const dashboard = ref<HealthDashboard | undefined>()

/** The router link and the quick-action dialogs, which these tests do not open. */
const DASHBOARD_STUBS = {
  RouterLink: RouterLinkStub,
  HealthWaterFormDialog: true,
  HealthPoopFormDialog: true,
  HealthWeightFormDialog: true,
}

vi.mock('@/features/health/composables/useHealth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/health/composables/useHealth')>()),
  useHealthDashboardQuery: () => ({
    data: dashboard,
    isPending: ref(false),
    isError: ref(false),
    refetch: vi.fn<() => void>(),
  }),
  useHealthChartQuery: () => ({ data: ref(undefined) }),
  useWaterEntriesQuery: () => ({ data: ref(undefined) }),
  useWeightEntriesQuery: () => ({ data: ref(undefined) }),
}))
vi.mock('@/features/config/composables/useRecordsPerPage', () => ({
  useRecordsPerPage: () => ({ recordsPerPage: ref(25) }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref({ units: 'metric', weightUnits: 'metric' }) }),
}))

function bmiNoDataLabel(weightKg: number | null): unknown {
  dashboard.value = {
    weightKg,
    bmi: null,
    fasting: null,
    targets: null,
  } as unknown as HealthDashboard
  const wrapper = mount(HealthDashboardView, {
    global: { plugins: [i18n], stubs: DASHBOARD_STUBS },
  })
  const label = wrapper
    .findAllComponents(HealthDashboardCard)
    .find((card) => card.props('title') === i18n.global.t('health.dashboard.bmi'))
    ?.props('noDataLabel')
  wrapper.unmount()
  return label
}

describe('HealthDashboardView BMI card', () => {
  it('asks for the height when there is a weight but no BMI', () => {
    expect(bmiNoDataLabel(70)).toBe(i18n.global.t('health.dashboard.noHeightData'))
  })

  it('reports missing weight when there is no weight', () => {
    expect(bmiNoDataLabel(null)).toBe(i18n.global.t('health.dashboard.noWeightData'))
  })
})
