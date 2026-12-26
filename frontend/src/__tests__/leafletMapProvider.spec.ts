import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const tileLayerSpy = vi.hoisted(() => vi.fn<typeof import('leaflet').tileLayer>())

vi.mock('leaflet', async (importOriginal) => {
  const actual = await importOriginal<typeof import('leaflet')>()
  tileLayerSpy.mockImplementation(actual.tileLayer)
  return { ...actual, tileLayer: tileLayerSpy }
})

import { CircleMarker, Layer, Polyline } from 'leaflet'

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
    expect(boundsOf({ lines: [] })).toBeNull()
  })

  it('returns a degenerate box for a single point', () => {
    expect(boundsOf({ lines: [{ points: [{ lat: 10, lng: 20 }], color: '#000' }] })).toEqual([
      [10, 20],
      [10, 20],
    ])
  })

  it('spans the min/max latitude and longitude of all points', () => {
    expect(
      boundsOf({
        lines: [
          {
            points: [
              { lat: 10, lng: -5 },
              { lat: -2, lng: 30 },
            ],
            color: '#000',
          },
          { points: [{ lat: 4, lng: 12 }], color: '#111' },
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
        lines: [{ points: [{ lat: 0, lng: 0 }], color: '#000' }],
        start: { lat: 50, lng: 60 },
        finish: { lat: -10, lng: -20 },
      }),
    ).toEqual([
      [-10, -20],
      [50, 60],
    ])
  })

  it('leaves the muted lines out when any line is not muted', () => {
    expect(
      boundsOf({
        lines: [
          { points: [{ lat: 80, lng: 170 }], color: '#000', muted: true },
          { points: [{ lat: 1, lng: 2 }], color: '#111' },
        ],
        start: { lat: 0, lng: 0 },
        finish: { lat: 3, lng: 4 },
      }),
    ).toEqual([
      [0, 0],
      [3, 4],
    ])
  })

  it('bounds every line when all of them are muted', () => {
    expect(
      boundsOf({
        lines: [
          { points: [{ lat: 80, lng: 170 }], color: '#000', muted: true },
          { points: [{ lat: 1, lng: 2 }], color: '#111', muted: true },
        ],
      }),
    ).toEqual([
      [1, 2],
      [80, 170],
    ])
  })
})

/** The tile server the maps under test are drawn with. */
const TILE_SERVER = {
  tileUrl: 'https://tiles.test/{z}/{x}/{y}.png',
  attribution: '&copy; Test tiles',
  fallback: { tileUrl: 'https://fallback.test/{z}/{x}/{y}.png', attribution: 'Fallback tiles' },
}

describe('createLeafletMapProvider', () => {
  it('names the provider and registers as available behind the seam', () => {
    const provider = createLeafletMapProvider(TILE_SERVER)
    expect(provider.name).toBe('leaflet')

    setMapProvider(provider)
    const { provider: active, isAvailable } = useMapProvider()
    expect(active.name).toBe('leaflet')
    expect(isAvailable).toBe(true)
  })

  it('gives the tile requests their own referrer policy, because the page sends none', () => {
    createLeafletMapProvider(TILE_SERVER).mount(document.createElement('div'), {
      track: { lines: [] },
    })

    expect(tileLayerSpy).toHaveBeenCalledWith(
      TILE_SERVER.tileUrl,
      expect.objectContaining({ referrerPolicy: 'strict-origin-when-cross-origin' }),
    )
  })

  it("outlines the start and finish markers in the theme's card colour, so they follow dark mode", () => {
    document.documentElement.style.setProperty('--card', 'rgb(39, 39, 42)')
    const added = vi.spyOn(Layer.prototype, 'addTo')
    const start = { lat: 45, lng: 6 }
    const finish = { lat: 45.1, lng: 6.1 }

    createLeafletMapProvider(TILE_SERVER).mount(document.createElement('div'), {
      track: { lines: [{ points: [start, finish], color: '#000' }], start, finish },
    })

    const markers = added.mock.contexts.filter((layer) => layer instanceof CircleMarker)
    expect(markers.map((marker) => marker.options.color)).toEqual([
      'rgb(39, 39, 42)',
      'rgb(39, 39, 42)',
    ])
    added.mockRestore()
    document.documentElement.style.removeProperty('--card')
  })

  it('draws each line that has points in its colour, the muted ones first, thinner and faded', () => {
    const added = vi.spyOn(Layer.prototype, 'addTo')

    createLeafletMapProvider(TILE_SERVER).mount(document.createElement('div'), {
      track: {
        lines: [
          {
            points: [
              { lat: 45, lng: 6 },
              { lat: 45.1, lng: 6.1 },
            ],
            color: '#b42318',
          },
          { points: [], color: '#185fa5', muted: true },
          {
            points: [
              { lat: 45.1, lng: 6.1 },
              { lat: 45.2, lng: 6.2 },
            ],
            color: '#466e15',
            muted: true,
          },
        ],
      },
    })

    const lines = added.mock.contexts.filter((layer) => layer instanceof Polyline)
    expect(lines.map(({ options }) => [options.color, options.weight, options.opacity])).toEqual([
      ['#466e15', 3, 0.35],
      ['#b42318', 4, 1],
    ])
    added.mockRestore()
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

/** One soft dot drawn on the heat canvas. */
interface Stamp {
  opacity: number
}

/** Stands in for the canvas jsdom does not have, and keeps the dots of the last drawing. */
function recordCanvas(): { stamps: Stamp[]; dotSizes: number[] } {
  const record = { stamps: [] as Stamp[], dotSizes: [] as number[] }
  const context = {
    globalAlpha: 1,
    clearRect: () => (record.stamps = []),
    drawImage(dot: HTMLCanvasElement) {
      record.dotSizes.push(dot.width)
      record.stamps.push({ opacity: context.globalAlpha })
    },
    beginPath() {},
    arc() {},
    closePath() {},
    fill() {},
    fillRect() {},
    putImageData() {},
    createLinearGradient: () => ({ addColorStop() {} }),
    getImageData: () => ({ data: new Uint8ClampedArray(4) }),
  }
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
    context as unknown as ReturnType<HTMLCanvasElement['getContext']>,
  )
  return record
}

describe('mountHeatmap', () => {
  /** The centre of a 600 × 400 px map. */
  const CENTRE = { lat: 38.7, lng: -9.1 }

  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(400)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  /** Lets the redraw Leaflet.heat queued run: Leaflet keeps the real `requestAnimationFrame`, so it is not faked. */
  function nextFrame(): Promise<void> {
    return new Promise((resolve) => requestAnimationFrame(() => resolve()))
  }

  /** Mounts a heatmap and centres it on {@link CENTRE} at a zoom, once the zoom has settled. */
  async function mountAt(zoom: number) {
    const viewports: MapViewport[] = []
    const heatmap = createLeafletMapProvider(TILE_SERVER).mountHeatmap(
      document.createElement('div'),
      {
        onViewportChange: (viewport) => viewports.push(viewport),
      },
    )
    // A box a little smaller than the map at this zoom, so it is the zoom fitted.
    const half = (150 * 360) / (256 * 2 ** zoom)
    heatmap.fitBounds([
      [CENTRE.lat - half / 2, CENTRE.lng - half],
      [CENTRE.lat + half / 2, CENTRE.lng + half],
    ])
    // Leaflet animates a zoom of a few levels, and reports the viewport when the animation ends.
    await vi.waitFor(() => expect(viewports[viewports.length - 1]!.zoom).toBe(zoom))
    return { heatmap, viewports }
  }

  /** A row of cells through the centre, side by side, as a street gives. */
  function street(zoom: number, cellSizePx: number, weight: number) {
    const step = (cellSizePx * 360) / (256 * 2 ** zoom)
    return [-2, -1, 0, 1, 2].map((i) => ({ lat: CENTRE.lat, lng: CENTRE.lng + i * step, weight }))
  }

  it.each([
    [3, 8],
    [8, 8],
    [12, 8],
    [16, 8],
    [17, 16],
    [19, 64],
  ])('draws each cell at its own weight at zoom %i', async (zoom, cellSizePx) => {
    const canvas = recordCanvas()
    const { heatmap } = await mountAt(zoom)

    for (const weight of [0.15, 0.6, 1]) {
      heatmap.setPoints(street(zoom, cellSizePx, weight), cellSizePx)
      await nextFrame()

      expect(canvas.stamps).toHaveLength(5)
      for (const stamp of canvas.stamps) {
        expect(stamp.opacity).toBeCloseTo(weight, 6)
      }
    }
    heatmap.destroy()
  })

  it('draws larger dots for larger cells, so they still touch', async () => {
    const canvas = recordCanvas()
    const { heatmap } = await mountAt(16)

    heatmap.setPoints(street(16, 8, 1), 8)
    await nextFrame()
    const small = canvas.dotSizes[canvas.dotSizes.length - 1]!
    heatmap.setPoints(street(16, 64, 1), 64)
    await nextFrame()

    expect(canvas.dotSizes[canvas.dotSizes.length - 1]).toBe(small * 8)
    expect(small).toBeGreaterThan(8)
    heatmap.destroy()
  })

  it('draws nothing more once destroyed, even with a redraw waiting', async () => {
    recordCanvas()
    const { heatmap } = await mountAt(12)

    heatmap.setPoints(street(12, 8, 1), 8)
    heatmap.destroy()

    const onError = vi.fn<(event: ErrorEvent) => void>((event) => event.preventDefault())
    window.addEventListener('error', onError)
    await nextFrame()
    window.removeEventListener('error', onError)
    expect(onError).not.toHaveBeenCalled()
  })

  it('draws points past the date line on the copy of the world the map shows', async () => {
    const canvas = recordCanvas()
    const viewports: MapViewport[] = []
    const heatmap = createLeafletMapProvider(TILE_SERVER).mountHeatmap(
      document.createElement('div'),
      {
        onViewportChange: (viewport) => viewports.push(viewport),
      },
    )
    heatmap.fitBounds([
      [-18, 179.6],
      [-17.5, 180.2],
    ])
    expect(viewports[viewports.length - 1]!.east).toBeGreaterThan(180)

    heatmap.setPoints(
      [
        { lat: -17.75, lng: 179.8, weight: 1 },
        { lat: -17.75, lng: 180.1, weight: 1 },
        // The same place on the main copy, off this view.
        { lat: -17.75, lng: -179.9, weight: 1 },
      ],
      8,
    )
    await nextFrame()

    expect(canvas.stamps).toHaveLength(2)
    heatmap.destroy()
  })

  it('reports the viewport at once', () => {
    recordCanvas()
    const onViewportChange = vi.fn<(viewport: MapViewport) => void>()

    const heatmap = createLeafletMapProvider(TILE_SERVER).mountHeatmap(
      document.createElement('div'),
      {
        onViewportChange,
      },
    )

    expect(onViewportChange).toHaveBeenCalledTimes(1)
    expect(onViewportChange.mock.calls[0]![0]).toMatchObject({ zoom: 2 })
    heatmap.destroy()
  })

  it.each([
    ['east', 190, -170],
    ['west', -186, 174],
  ])('returns to the main copy of the world when moved %s past it', async (_, moved, wrapped) => {
    recordCanvas()
    const { heatmap, viewports } = await mountAt(8)

    heatmap.fitBounds([
      [-18, moved - 0.5],
      [-17.5, moved + 0.5],
    ])

    const last = viewports[viewports.length - 1]!
    expect((last.west + last.east) / 2).toBeCloseTo(wrapped, 1)
    heatmap.destroy()
  })
})
