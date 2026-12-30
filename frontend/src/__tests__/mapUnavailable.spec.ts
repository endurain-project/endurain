import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { ref } from 'vue'

import { setMapProvider, type MapProvider } from '@/composables/useMapProvider'
import i18n from '@/i18n'
import ActivityMap from '@/features/activities/components/ActivityMap.vue'
import GlobalMapCanvas from '@/features/activities/components/GlobalMapCanvas.vue'
import HeatmapMap from '@/features/heatmap/components/HeatmapMap.vue'

vi.mock('@/providers', () => ({ useRenderProvidersReady: () => ref(true) }))

const global = { plugins: [i18n] }
const MAPS = [
  ['activity map', () => mount(ActivityMap, { props: { track: { lines: [] } }, global })],
  [
    'global map',
    () =>
      mount(GlobalMapCanvas, {
        props: { tracks: [], highlighted: new Set<string>(), dots: true },
        global,
      }),
  ],
  ['heatmap', () => mount(HeatmapMap, { props: { points: [], cellSizePx: 8 }, global })],
] as const

/** A map library that cannot start, as MapLibre when the browser gives it no WebGL 2 context. */
function fail(): never {
  throw new Error('no WebGL')
}
const BROKEN: MapProvider = {
  name: 'broken',
  mount: fail,
  mountHeatmap: fail,
  mountOverview: fail,
}

describe('a map that cannot be drawn', () => {
  beforeEach(() => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })
  afterEach(() => {
    vi.restoreAllMocks()
  })

  // First, as a registered provider stays for the rest of the file.
  it.each(MAPS)('the %s says so when no map provider is registered', async (_, mountMap) => {
    const wrapper = mountMap()
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.unavailable.title'))
    expect(wrapper.find('button').exists()).toBe(false)
  })

  it.each(MAPS)('the %s says so when creating it throws', async (_, mountMap) => {
    setMapProvider(BROKEN)

    const wrapper = mountMap()
    await wrapper.vm.$nextTick()

    expect(wrapper.text()).toContain(i18n.global.t('activities.heatmap.unavailable.title'))
    expect(wrapper.find('button').exists()).toBe(false)
    expect(console.error).toHaveBeenCalledOnce()
  })
})
