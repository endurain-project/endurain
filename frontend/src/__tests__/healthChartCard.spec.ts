import { computed } from 'vue'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import HealthChartCard from '@/features/health/components/HealthChartCard.vue'

vi.mock('vue-i18n', () => ({
  useI18n: () => ({ t: (key: string) => key, locale: computed(() => 'en') }),
}))

const NOTE = '[data-testid="chart-bucket-note"]'
const LEGEND = '[data-testid="chart-legend"]'

describe('HealthChartCard bucket caption', () => {
  it.each(['week', 'month'] as const)('explains a %s aggregation', (bucket) => {
    const wrapper = mount(HealthChartCard, {
      props: { title: 'Steps', accentColor: '#000', bucket },
    })

    expect(wrapper.get(NOTE).text()).toBe(`health.chartBucket.${bucket}`)
  })

  it('shows nothing for daily bars or when no bucket is given', () => {
    const daily = mount(HealthChartCard, {
      props: { title: 'Steps', accentColor: '#000', bucket: 'day' },
    })
    const none = mount(HealthChartCard, { props: { title: 'Steps', accentColor: '#000' } })

    expect(daily.find(NOTE).exists()).toBe(false)
    expect(none.find(NOTE).exists()).toBe(false)
  })
})

describe('HealthChartCard legend', () => {
  it('names each series beside a square swatch of its colour, outlined when dashed', () => {
    const wrapper = mount(HealthChartCard, {
      props: {
        title: 'Sleep',
        accentColor: '#000',
        series: [
          { label: 'Sleep', data: [1], color: 'rgb(1, 2, 3)' },
          { label: 'Target', data: [1], color: 'rgb(4, 5, 6)', dashed: true },
        ],
      },
    })

    const items = wrapper.get(LEGEND).findAll('li')
    expect(items.map((item) => item.text())).toEqual(['Sleep', 'Target'])
    const [solid, dashed] = items.map((item) => item.get('span').element as HTMLElement)
    expect(solid?.style.backgroundColor).toBe('rgb(1, 2, 3)')
    expect(dashed?.style.borderColor).toBe('rgb(4, 5, 6)')
    expect(dashed?.classList).toContain('border-dashed')
  })

  it('has no legend for a single series', () => {
    const wrapper = mount(HealthChartCard, {
      props: { title: 'Sleep', accentColor: '#000', series: [{ label: 'Sleep', data: [1] }] },
    })

    expect(wrapper.find(LEGEND).exists()).toBe(false)
  })
})
