import { describe, expect, it, vi } from 'vitest'

const tileLayerSpy = vi.hoisted(() => vi.fn<typeof import('leaflet').tileLayer>())

vi.mock('leaflet', async (importOriginal) => {
  const actual = await importOriginal<typeof import('leaflet')>()
  tileLayerSpy.mockImplementation(actual.tileLayer)
  return { ...actual, tileLayer: tileLayerSpy }
})

import leaflet from 'leaflet'

import type { MapViewport } from '@/composables/useMapProvider'

import { setMapProvider, useMapProvider } from '@/composables/useMapProvider'
import {
  boundsOf,
  createLeafletMapProvider,
  toHeatLatLngs,
  toLatLngs,
} from '@/providers/leafletMapProvider'

describe('toLatLngs', () => {
  it('converts geo points to [lat, lng] tuples preserving order', () => {
    expect(
      toLatLngs([
        { lat: 1, lng: 2 },
        { lat: 3, lng: 4 },
      ]),
    ).toEqual([
      [1, 2],
      [3, 4],
    ])
  })

  it('returns an empty array when there are no points', () => {
    expect(toLatLngs([])).toEqual([])
  })
})

describe('boundsOf', () => {
  it('returns null for an empty track', () => {
    expect(boundsOf({ points: [] })).toBeNull()
  })

  it('returns a degenerate box for a single point', () => {
    expect(boundsOf({ points: [{ lat: 10, lng: 20 }] })).toEqual([
      [10, 20],
      [10, 20],
    ])
  })

  it('spans the min/max latitude and longitude of all points', () => {
    expect(
      boundsOf({
        points: [
          { lat: 10, lng: -5 },
          { lat: -2, lng: 30 },
          { lat: 4, lng: 12 },
        ],
      }),
    ).toEqual([
      [-2, -5],
      [10, 30],
    ])
  })

  it('includes start and finish markers when computing bounds', () => {
    expect(
      boundsOf({
        points: [{ lat: 0, lng: 0 }],
        start: { lat: 50, lng: 60 },
        finish: { lat: -10, lng: -20 },
      }),
    ).toEqual([
      [-10, -20],
      [50, 60],
    ])
  })
})

describe('createLeafletMapProvider', () => {
  it('names the provider and registers as available behind the seam', () => {
    const provider = createLeafletMapProvider()
    expect(provider.name).toBe('leaflet')

    setMapProvider(provider)
    const { provider: active, isAvailable } = useMapProvider()
    expect(active.name).toBe('leaflet')
    expect(isAvailable).toBe(true)
  })

  it('gives the tile requests their own referrer policy, because the page sends none', () => {
    createLeafletMapProvider().mount(document.createElement('div'), { track: { points: [] } })

    expect(tileLayerSpy).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({ referrerPolicy: 'strict-origin-when-cross-origin' }),
    )
  })
})

describe('toHeatLatLngs', () => {
  it('converts weighted points to [lat, lng, intensity] tuples preserving order', () => {
    expect(
      toHeatLatLngs([
        { lat: 1, lng: 2, weight: 0.5 },
        { lat: 3, lng: 4, weight: 1 },
      ]),
    ).toEqual([
      [1, 2, 0.5],
      [3, 4, 1],
    ])
  })
})

describe('mountHeatmap', () => {
  it('registers the heat layer on the Leaflet object the provider calls', () => {
    expect(typeof leaflet.heatLayer).toBe('function')
  })

  it('reports the viewport at once and redraws the points it is given', () => {
    // The heat layer draws on a canvas, which jsdom does not have.
    const setLatLngs = vi.fn<(latlngs: [number, number, number][]) => void>()
    const layer = { addTo: () => layer, setLatLngs }
    const heatLayerSpy = vi
      .spyOn(leaflet, 'heatLayer')
      .mockReturnValue(layer as unknown as ReturnType<typeof leaflet.heatLayer>)
    const onViewportChange = vi.fn<(viewport: MapViewport) => void>()

    const heatmap = createLeafletMapProvider().mountHeatmap(document.createElement('div'), {
      points: [{ lat: 1, lng: 2, weight: 1 }],
      onViewportChange,
    })
    heatmap.setPoints([{ lat: 3, lng: 4, weight: 0.5 }])

    expect(heatLayerSpy).toHaveBeenCalledWith([[1, 2, 1]], expect.objectContaining({ max: 1 }))
    expect(onViewportChange).toHaveBeenCalledTimes(1)
    expect(onViewportChange.mock.calls[0]![0]).toMatchObject({ zoom: 2 })
    expect(setLatLngs).toHaveBeenCalledWith([[3, 4, 0.5]])
    heatmap.destroy()
    heatLayerSpy.mockRestore()
  })
})
