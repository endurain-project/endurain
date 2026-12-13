import { describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { ref } from 'vue'

import i18n from '@/i18n'
import HeatmapMap from '@/features/heatmap/components/HeatmapMap.vue'

vi.mock('@/providers', () => ({ useRenderProvidersReady: () => ref(true) }))

describe('HeatmapMap', () => {
  it('says maps are not available when no map provider is registered', () => {
    const wrapper = mount(HeatmapMap, {
      props: { points: [], cellSizePx: 8 },
      global: { plugins: [i18n] },
    })

    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.unavailable.title'))
  })
})
