import { computed } from 'vue'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import HealthChartCard from '@/features/health/components/HealthChartCard.vue'

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key, locale: computed(() => 'en') }),
}))

describe('HealthChartCard bucket caption', () => {
  it.each(['week', 'month'] as const)('explains a %s aggregation', (bucket) => {
    const wrapper = mount(HealthChartCard, {
      props: { title: 'Steps', bucket },
    })

    expect(wrapper.text()).toContain(`health.chartBucket.${bucket}`)
  })

  it('shows nothing for daily bars', () => {
    const daily = mount(HealthChartCard, {
      props: { title: 'Steps', bucket: 'day' },
    })

    expect(daily.text()).toBe('Steps')
  })
})
