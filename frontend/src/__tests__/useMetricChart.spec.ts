import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { expect, it, vi } from 'vitest'

import type { ChartInstance, ChartRenderOptions } from '@/composables/useChartProvider'

import { useMetricChart } from '@/composables/useMetricChart'
import { useTheme } from '@/composables/useTheme'

const update = vi.fn<ChartInstance['update']>()

vi.mock('@/providers', () => ({ useRenderProvidersReady: () => ref(true) }))
vi.mock('@/composables/useChartProvider', () => ({
  useChartProvider: () => ({ provider: { mount: () => ({ update, destroy: () => {} }) } }),
}))

it('draws the chart again in the colours of the other theme', async () => {
  const options: ChartRenderOptions = { kind: 'line', series: [] }
  const wrapper = mount(
    defineComponent({
      setup() {
        useMetricChart(options)
        return () => h('div', { ref: 'chartContainer' })
      },
    }),
  )
  expect(update).not.toHaveBeenCalled()

  useTheme().toggle()
  await nextTick()

  expect(update).toHaveBeenCalledExactlyOnceWith(options)
  wrapper.unmount()
})
