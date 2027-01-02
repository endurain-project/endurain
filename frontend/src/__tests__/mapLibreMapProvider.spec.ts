import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { LineString } from 'geojson'

import type { MapViewport } from '@/composables/useMapProvider'

import { isMapStyleUrl } from '@/lib/mapStyle'
import { rasterTileUrls, requestPmtiles } from '@/providers/mapLibreMap'
import { boundsOf, createMapLibreMapProvider } from '@/providers/mapLibreMapProvider'
import { FakeMap, maps } from './fixtures/maplibre'

vi.mock('maplibre-gl', async (importOriginal) => {
  const { FakeMap, FakeMarker } = await import('./fixtures/maplibre')
  return {
    ...(await importOriginal<typeof import('maplibre-gl')>()),
    Map: FakeMap,
    Marker: FakeMarker,
  }
})

/** What the tests read of a merged style. */
interface FakeStyle {
  glyphs: string
  sources: object
  layers: { id: string }[]
}

const RASTER = { tileUrl: 'https://tiles.test/{z}/{x}/{y}.png', attribution: 'Test tiles' }
const STYLE = { tileUrl: 'https://maps.test/style.json', attribution: 'Test style' }
const START = { lat: 45, lng: 6 }
const FINISH = { lat: 45.1, lng: 6.1 }
const TRACK = {
  lines: [{ points: [START, FINISH], color: '#b42318' }],
  start: START,
  finish: FINISH,
}

beforeEach(() => {
  maps.length = 0
})

describe('isMapStyleUrl', () => {
  it.each([STYLE.tileUrl, `${STYLE.tileUrl}?key=abc`, 'http://localhost:8080/light.JSON'])(
    'accepts %s',
    (url) => {
      expect(isMapStyleUrl(url)).toBe(true)
    },
  )

  it.each([
    RASTER.tileUrl,
    'https://tile.example.com/{z}/{x}/{y}.json',
    'https://maps.example.com/planet.pmtiles',
    'maps.example.com/style.json',
    'https://maps.example.com/tiles?file=style.json',
  ])('refuses %s', (url) => {
    expect(isMapStyleUrl(url)).toBe(false)
  })
})

describe('rasterTileUrls', () => {
  it('spreads subdomains and asks for sharp tiles where the template offers them', () => {
    expect(rasterTileUrls('https://{s}.tiles.test/{z}/{x}/{y}{r}.png')).toEqual([
      'https://a.tiles.test/{z}/{x}/{y}{ratio}.png',
      'https://b.tiles.test/{z}/{x}/{y}{ratio}.png',
      'https://c.tiles.test/{z}/{x}/{y}{ratio}.png',
    ])
    expect(rasterTileUrls(RASTER.tileUrl)).toEqual([RASTER.tileUrl])
  })
})

/** The start of a PMTiles file for zooms 0 to 5: its header, and a root directory without entries. */
function emptyPmtiles(): ArrayBuffer {
  const bytes = new Uint8Array(128)
  bytes.set(new TextEncoder().encode('PMTiles'))
  const view = new DataView(bytes.buffer)
  view.setUint8(7, 3)
  view.setBigUint64(8, 127n, true)
  view.setBigUint64(16, 1n, true)
  // The directory is not compressed.
  view.setUint8(97, 1)
  view.setUint8(101, 5)
  return bytes.buffer
}

describe('requestPmtiles', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('asks for a file again after a request for it failed', async () => {
    const fetch = vi
      .fn<() => Promise<Response>>()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue(new Response(emptyPmtiles(), { status: 206 }))
    vi.stubGlobal('fetch', fetch)
    const read = () =>
      requestPmtiles(
        { url: 'pmtiles://https://maps.test/region.pmtiles', type: 'json' },
        new AbortController(),
      )

    await expect(read()).rejects.toThrow('Failed to fetch')
    await expect(read()).resolves.toMatchObject({ data: { maxzoom: 5 } })
    await read()
    expect(fetch).toHaveBeenCalledTimes(2)
  })
})

describe('boundsOf', () => {
  it('returns null for an empty track', () => {
    expect(boundsOf({ lines: [] })).toBeNull()
  })

  it('spans every line and the markers', () => {
    expect(
      boundsOf({
        lines: [
          { points: [{ lat: 10, lng: -5 }], color: '#000' },
          { points: [{ lat: 4, lng: 12 }], color: '#111' },
        ],
        start: { lat: 50, lng: 60 },
        finish: { lat: -10, lng: -20 },
      })?.toArray(),
    ).toEqual([
      [-20, -10],
      [60, 50],
    ])
  })

  it('leaves the muted lines out, unless all of them are muted', () => {
    const muted = { points: [{ lat: 80, lng: 170 }], color: '#000', muted: true }
    const line = { points: [{ lat: 1, lng: 2 }], color: '#111' }
    expect(boundsOf({ lines: [muted, line] })?.toArray()).toEqual([
      [2, 1],
      [2, 1],
    ])
    expect(boundsOf({ lines: [muted, { ...line, muted: true }] })?.toArray()).toEqual([
      [2, 1],
      [170, 80],
    ])
  })
})

describe('mount', () => {
  it('draws raster tiles under the track, with a referrer policy because the page sends none', () => {
    createMapLibreMapProvider(RASTER).mount(document.createElement('div'), { track: TRACK })

    const { style, transformRequest, attributionControl } = maps[0]!.options
    expect(style.sources.tiles).toMatchObject({ type: 'raster', tiles: [RASTER.tileUrl] })
    expect(style.layers.map(({ id }) => id)).toEqual([
      'tiles',
      'endurain-lines',
      'endurain-markers',
    ])
    expect(attributionControl.customAttribution).toBe(RASTER.attribution)
    expect(transformRequest('https://tiles.test/1/2/3.png')).toEqual({
      url: 'https://tiles.test/1/2/3.png',
      referrerPolicy: 'strict-origin-when-cross-origin',
    })
    expect(maps[0]!.styles).toEqual([])
  })

  it('has the track on the map before a style loads, then puts the style under it', () => {
    createMapLibreMapProvider(STYLE).mount(document.createElement('div'), { track: TRACK })

    const map = maps[0]!
    expect(Object.keys(map.options.style.sources)).toEqual(['endurain-track'])
    const [url, { transformStyle }] = map.styles[0] as [
      string,
      { transformStyle: (previous: object, next: object) => FakeStyle },
    ]
    expect(url).toBe(STYLE.tileUrl)
    const merged = transformStyle(map.options.style, {
      version: 8,
      glyphs: 'https://maps.test/fonts',
      sources: { roads: {}, track: {} },
      layers: [{ id: 'roads' }, { id: 'lines' }],
    })
    expect(merged.glyphs).toBe('https://maps.test/fonts')
    expect(Object.keys(merged.sources)).toEqual(['roads', 'track', 'endurain-track'])
    expect(merged.layers.map(({ id }) => id)).toEqual([
      'roads',
      'lines',
      'endurain-lines',
      'endurain-markers',
    ])
  })

  it('draws the muted lines first, thinner and faded, and the markers', () => {
    createMapLibreMapProvider(RASTER).mount(document.createElement('div'), {
      track: {
        ...TRACK,
        lines: [
          ...TRACK.lines,
          { points: [], color: '#185fa5', muted: true },
          { points: [START, FINISH], color: '#466e15', muted: true },
        ],
      },
    })

    const { features } = maps[0]!.options.style.sources['endurain-track']!.data!
    expect(features.map(({ properties }) => properties)).toEqual([
      { color: '#466e15', width: 3, opacity: 0.35 },
      { color: '#b42318', width: 4, opacity: 1 },
      { color: '#639922' },
      { color: '#e24b4a' },
    ])
    expect((features[1]!.geometry as LineString).coordinates).toEqual([
      [6, 45],
      [6.1, 45.1],
    ])
  })

  it('draws a new track, also one given before the map has loaded, and frees the map', () => {
    const instance = createMapLibreMapProvider(RASTER).mount(document.createElement('div'), {
      track: { lines: [] },
    })
    const map = maps[0]!

    instance.update({ track: TRACK })
    map.load()
    expect(map.data['endurain-track']?.features).toHaveLength(3)
    expect(map.center.lng).toBeCloseTo(6.05)
    instance.destroy()
    expect(map.removed).toBe(true)
  })

  it("fades the route and draws the stretch a draft trim keeps in the activity's colour", () => {
    createMapLibreMapProvider(RASTER).mount(document.createElement('div'), {
      track: { ...TRACK, preview: [START, START] },
    })

    const { features } = maps[0]!.options.style.sources['endurain-track']!.data!
    expect(features.map(({ properties }) => properties)).toEqual([
      { color: '#b42318', width: 4, opacity: 0.25 },
      { color: '#b42318', width: 4, opacity: 1 },
      { color: '#639922' },
      { color: '#e24b4a' },
    ])
    expect((features[1]!.geometry as LineString).coordinates).toEqual([
      [6, 45],
      [6, 45],
    ])
  })

  it('holds the viewport while a preview updates, so a drag does not zoom the map', () => {
    const fit = vi.spyOn(FakeMap.prototype, 'fitBounds').mockImplementation(() => undefined)
    const instance = createMapLibreMapProvider(RASTER).mount(document.createElement('div'), {
      track: TRACK,
    })
    expect(fit).toHaveBeenCalledTimes(1)

    instance.update({
      track: { ...TRACK, preview: [START, START] },
      fitOnUpdate: false,
    })
    expect(fit).toHaveBeenCalledTimes(1)

    // Drafting stops, the preview goes away, and the route is framed again.
    instance.update({ track: TRACK })
    expect(fit).toHaveBeenCalledTimes(2)
    fit.mockRestore()
  })
})

describe('mountHeatmap', () => {
  function mountHeatmap() {
    const viewports: MapViewport[] = []
    const heatmap = createMapLibreMapProvider(RASTER).mountHeatmap(document.createElement('div'), {
      onViewportChange: (viewport) => viewports.push(viewport),
    })
    maps[0]!.load()
    return { heatmap, viewports, map: maps[0]! }
  }

  it('reports the viewport at once, in zoom levels of 256-pixel tiles', () => {
    const { viewports } = mountHeatmap()
    expect(viewports).toHaveLength(1)
    expect(viewports[0]).toMatchObject({ zoom: 2 })
  })

  it.each([
    ['east', 190, -170],
    ['west', -186, 174],
  ])('reports the main copy of the world when moved %s past it', (_, moved, wrapped) => {
    const { map, viewports } = mountHeatmap()
    map.jumpTo({ center: [moved, 0], zoom: 8 })
    const last = viewports[viewports.length - 1]!
    expect((last.west + last.east) / 2).toBeCloseTo(wrapped, 5)
  })

  it('draws the cells with their weight, in dots that keep the size of a cell between zoom levels', () => {
    const { heatmap, map } = mountHeatmap()
    map.jumpTo({ center: [6, 45], zoom: 11.2 })
    heatmap.setPoints([{ lat: 45, lng: 6, weight: 0.6 }], 8)

    expect(map.data['endurain-heat']?.features).toMatchObject([
      { properties: { weight: 0.6 }, geometry: { coordinates: [6, 45] } },
    ])
    expect(map.paint['endurain-heat.heatmap-radius']).toEqual([
      'interpolate',
      ['exponential', 2],
      ['zoom'],
      10,
      8,
      12,
      32,
    ])
  })
})
