import { map as createMap, type Map as LeafletMap } from 'leaflet'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/** The parts of a MapLibre map the layer uses. */
interface FakeMap {
  options: Record<string, unknown>
  handlers: Record<string, (event: object) => void>
  style: { _loaded: boolean }
  features: object[]
  remove: () => void
  on: (event: string, handler: (event: object) => void) => void
  once: (event: string, handler: (event: object) => void) => void
  getStyle: () => object
  getContainer: () => object
  queryRenderedFeatures: () => object[] | undefined
}

const maps = vi.hoisted(() => [] as FakeMap[])
/** What the module set up when it was imported. */
const setUp = vi.hoisted(() => ({ protocols: [] as string[], worker: '' }))

vi.mock('maplibre-gl', () => ({
  addProtocol: (name: string) => void setUp.protocols.push(name),
  setWorkerUrl: (url: string) => void (setUp.worker = url),
}))
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?url', () => ({ default: '/worker.mjs' }))
vi.mock('pmtiles', () => ({
  Protocol: class {
    tile = vi.fn<(...args: unknown[]) => void>()
  },
}))
vi.mock('@maplibre/maplibre-gl-leaflet', async () => {
  const { Layer } = await import('leaflet')
  class FakeLayer extends Layer {
    gl: FakeMap | null = null
    constructor(private readonly settings: Record<string, unknown>) {
      super()
    }
    override onAdd(): this {
      const handlers: FakeMap['handlers'] = {}
      const register = (event: string, handler: (event: object) => void): void => {
        handlers[event] = handler
      }
      this.gl = {
        options: this.settings,
        handlers,
        style: { _loaded: false },
        features: [{}],
        remove: vi.fn<() => void>(),
        on: register,
        once: register,
        getContainer: () => ({ clientWidth: 100, clientHeight: 100 }),
        getStyle: () => ({ sources: { map: { type: 'vector' } } }),
        queryRenderedFeatures: () => this.gl?.features,
      }
      maps.push(this.gl)
      return this
    }
    override onRemove(): this {
      this.gl?.remove()
      return this
    }
    getMaplibreMap(): FakeMap | null {
      return this.gl
    }
  }
  return { maplibreGL: (settings: Record<string, unknown>) => new FakeLayer(settings) }
})

import { DEFAULT_MAP_CONFIG } from '@/features/config/defaults'
import { isMapStyleUrl } from '@/lib/mapStyle'
import { createLeafletMapProvider } from '@/providers/leafletMapProvider'
import { addStyleLayer } from '@/providers/mapStyleLayer'

const STYLE = 'https://maps.example.com/style.json'

describe('isMapStyleUrl', () => {
  it.each([STYLE, `${STYLE}?key=abc`, 'http://localhost:8080/light.JSON'])('accepts %s', (url) => {
    expect(isMapStyleUrl(url)).toBe(true)
  })

  it.each([
    'https://tile.example.com/{z}/{x}/{y}.png',
    'https://tile.example.com/{z}/{x}/{y}.json',
    'https://maps.example.com/planet.pmtiles',
    'maps.example.com/style.json',
    'https://maps.example.com/tiles?file=style.json',
  ])('refuses %s', (url) => {
    expect(isMapStyleUrl(url)).toBe(false)
  })
})

describe('addStyleLayer', () => {
  let leafletMap: LeafletMap
  const onFailure = vi.fn<() => void>()

  beforeEach(() => {
    vi.useFakeTimers()
    onFailure.mockClear()
    maps.length = 0
    leafletMap = createMap(document.createElement('div')).setView([0, 0], 2)
    addStyleLayer(leafletMap, STYLE, 'Example', onFailure)
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('draws the style with the pmtiles protocol and a same-origin worker', () => {
    expect(maps[0]!.options).toMatchObject({
      style: STYLE,
      attributionControl: { customAttribution: 'Example' },
    })
    expect(setUp).toEqual({ protocols: ['pmtiles'], worker: '/worker.mjs' })
  })

  it('gives way once when the style fails', () => {
    maps[0]!.handlers['error']!({})
    maps[0]!.handlers['error']!({})
    vi.advanceTimersByTime(60_000)
    expect(maps[0]!.remove).toHaveBeenCalledOnce()
    expect(onFailure).toHaveBeenCalledOnce()
  })

  it('gives way when nothing is drawn in time', () => {
    vi.advanceTimersByTime(14_000)
    expect(onFailure).not.toHaveBeenCalled()
    vi.advanceTimersByTime(2_000)
    expect(onFailure).toHaveBeenCalledOnce()
  })

  it('gives way when the tiles load but draw nothing', () => {
    maps[0]!.features = []
    maps[0]!.handlers['load']!({})
    vi.advanceTimersByTime(0)
    expect(onFailure).toHaveBeenCalledOnce()
  })

  it('stays once it has drawn', () => {
    maps[0]!.handlers['load']!({})
    maps[0]!.handlers['error']!({ sourceId: 'map' })
    vi.advanceTimersByTime(60_000)
    expect(onFailure).not.toHaveBeenCalled()
  })

  it('ignores a missing font but not a failed source', () => {
    maps[0]!.style._loaded = true
    maps[0]!.handlers['error']!({})
    vi.advanceTimersByTime(0)
    expect(onFailure).not.toHaveBeenCalled()
    maps[0]!.handlers['error']!({ sourceId: 'map' })
    vi.advanceTimersByTime(0)
    expect(onFailure).toHaveBeenCalledOnce()
  })

  it('does nothing after the map was removed', () => {
    maps[0]!.handlers['error']!({})
    leafletMap.remove()
    vi.advanceTimersByTime(60_000)
    expect(onFailure).not.toHaveBeenCalled()
  })
})

describe('createLeafletMapProvider with a style', () => {
  const track = { lines: [{ points: [{ lat: 1, lng: 2 }], color: '#000' }] }
  const context = vi.spyOn(HTMLCanvasElement.prototype, 'getContext')
  let target: HTMLElement

  beforeEach(() => {
    maps.length = 0
    target = document.createElement('div')
    context.mockReturnValue({} as never)
  })
  afterAll(() => {
    context.mockRestore()
  })

  const mount = () =>
    createLeafletMapProvider({
      tileUrl: STYLE,
      attribution: 'Example',
      fallback: DEFAULT_MAP_CONFIG,
    }).mount(target, { track })

  it('draws the style, and the default tiles once it fails', async () => {
    mount()
    await vi.waitFor(() => expect(maps).toHaveLength(1))
    expect(maps[0]!.options).toMatchObject({ style: STYLE })
    expect(target.innerHTML).not.toContain('OpenStreetMap')
    maps[0]!.handlers['error']!({})
    await vi.waitFor(() => expect(target.innerHTML).toContain('OpenStreetMap'))
  })

  it('draws the default tiles without WebGL 2', async () => {
    context.mockReturnValue(null)
    mount()
    await vi.waitFor(() => expect(target.innerHTML).toContain('OpenStreetMap'))
    expect(maps).toHaveLength(0)
  })

  it('adds nothing to a map removed while MapLibre loads', async () => {
    mount().destroy()
    await vi.dynamicImportSettled()
    expect(maps).toHaveLength(0)
  })
})
