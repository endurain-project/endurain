import { describe, expect, it } from 'vitest'

import {
  setChartProvider,
  useChartProvider,
  type ChartProvider,
} from '@/composables/useChartProvider'
import { setMapProvider, useMapProvider, type MapProvider } from '@/composables/useMapProvider'

describe('useChartProvider', () => {
  it('defaults to the no-op provider and reports unavailable', () => {
    const { provider, isAvailable } = useChartProvider()
    expect(provider.name).toBe('noop')
    expect(isAvailable).toBe(false)
    // The no-op mount returns an inert handle that never throws.
    const instance = provider.mount(document.createElement('div'), { kind: 'line', series: [] })
    expect(() => {
      instance.update({ kind: 'bar', series: [] })
      instance.highlight({ from: 0, to: 1 })
      instance.destroy()
    }).not.toThrow()
  })

  it('registers a concrete provider and reports available', () => {
    const fake: ChartProvider = {
      name: 'fake-chart',
      mount: () => ({ update: () => {}, highlight: () => {}, destroy: () => {} }),
    }
    setChartProvider(fake)
    const { provider, isAvailable } = useChartProvider()
    expect(provider.name).toBe('fake-chart')
    expect(isAvailable).toBe(true)
  })
})

describe('useMapProvider', () => {
  it('defaults to the no-op provider and reports unavailable', () => {
    const { provider, isAvailable } = useMapProvider()
    expect(provider.name).toBe('noop')
    expect(isAvailable).toBe(false)
    const instance = provider.mount(document.createElement('div'), { track: { lines: [] } })
    expect(() => {
      instance.update({ track: { lines: [] } })
      instance.recenter()
      instance.destroy()
    }).not.toThrow()
    const heatmap = provider.mountHeatmap(document.createElement('div'), {
      onViewportChange: () => {},
    })
    expect(() => {
      heatmap.setPoints([{ lat: 1, lng: 2, weight: 1 }], 8)
      heatmap.fitBounds([
        [0, 0],
        [1, 1],
      ])
      heatmap.destroy()
    }).not.toThrow()
  })

  it('registers a concrete provider and reports available', () => {
    const fake: MapProvider = {
      name: 'fake-map',
      mount: () => ({ update: () => {}, recenter: () => {}, destroy: () => {} }),
      mountHeatmap: () => ({ setPoints: () => {}, fitBounds: () => {}, destroy: () => {} }),
      mountOverview: () => ({ update: () => {}, recenter: () => {}, destroy: () => {} }),
    }
    setMapProvider(fake)
    const { provider, isAvailable } = useMapProvider()
    expect(provider.name).toBe('fake-map')
    expect(isAvailable).toBe(true)
  })
})
