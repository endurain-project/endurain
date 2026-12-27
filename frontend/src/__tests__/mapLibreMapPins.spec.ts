import { beforeEach, describe, expect, it, vi } from 'vitest'

import { h } from 'vue'

import type { MapPin, MapRenderOptions } from '@/composables/useMapProvider'

import { createMapLibreMapProvider } from '@/providers/mapLibreMapProvider'
import { maps } from './fixtures/maplibre'

vi.mock('maplibre-gl', async (importOriginal) => {
  const { FakeMap, FakeMarker } = await import('./fixtures/maplibre')
  return {
    ...(await importOriginal<typeof import('maplibre-gl')>()),
    Map: FakeMap,
    Marker: FakeMarker,
  }
})

const SOUTH = { lat: 38.7, lng: -9.1 }
const NORTH = { lat: 38.8, lng: -9.1 }
const MIDDLE = { lat: 38.75, lng: -9.1 }

const TRACK: MapRenderOptions['track'] = {
  lines: [{ points: [SOUTH, MIDDLE, NORTH], color: '#b42318' }],
  start: SOUTH,
  finish: NORTH,
}

const pin = (id: string, point = MIDDLE): MapPin => ({
  id,
  point,
  label: `Best ${id}`,
  content: () => h('b', id),
})

describe('pins and the highlight of a MapLibre map', () => {
  let target: HTMLElement

  beforeEach(() => {
    maps.length = 0
    target = document.createElement('div')
  })

  const mount = (options: Partial<MapRenderOptions> = {}) => {
    const map = createMapLibreMapProvider({
      tileUrl: 'https://tiles.test/{z}/{x}/{y}.png',
      attribution: '',
    }).mount(target, { track: TRACK, ...options })
    maps[0]!.load()
    return map
  }
  const icons = () => [...target.querySelectorAll<HTMLElement>('[title]')]
  /** The colour, width and opacity of each line, bottom first. */
  const lines = () =>
    maps[0]!.data['endurain-track']!.features.filter(
      ({ geometry }) => geometry.type === 'LineString',
    ).map(({ properties }) => [properties!.color, properties!.width, properties!.opacity])

  it('draws the content of a pin with its label as the tooltip, out of the way of the keyboard', () => {
    mount({ pins: [pin('5k')] })

    expect(icons().map((icon) => [icon.textContent, icon.title])).toEqual([['5k', 'Best 5k']])
    expect(icons()[0]!.hasAttribute('tabindex')).toBe(false)
  })

  it('leaves out a pin that would cover an earlier one', () => {
    mount({
      pins: [pin('5k'), pin('1k', { ...MIDDLE, lat: MIDDLE.lat + 1e-5 }), pin('10k', NORTH)],
    })

    expect(icons().map((icon) => icon.textContent)).toEqual(['5k', '10k'])
  })

  it('brings a left-out pin back once the map is close enough', () => {
    mount({ pins: [pin('5k'), pin('1k', { ...MIDDLE, lat: MIDDLE.lat + 1e-3 })] })
    expect(icons().map((icon) => icon.textContent)).toEqual(['5k'])

    maps[0]!.jumpTo({ center: MIDDLE, zoom: 17 })

    expect(icons().map((icon) => icon.textContent)).toEqual(['5k', '1k'])
  })

  it('keeps the view where the user moved it when only the highlight changes', () => {
    const map = mount()
    maps[0]!.jumpTo({ center: NORTH, zoom: 15 })

    map.update({ track: TRACK, highlight: { points: [SOUTH, MIDDLE], color: '#b42318' } })

    expect(maps[0]!.center.lat).toBe(NORTH.lat)
    expect(maps[0]!.zoom).toBe(15)
  })

  it('reports the pin that is pointed at, left and clicked to the current handlers', () => {
    const first = vi.fn<(id: string | null) => void>()
    const hover = vi.fn<(id: string | null) => void>()
    const select = vi.fn<(id: string) => void>()
    const pins = [pin('5k')]
    const map = mount({ pins, onPinHover: first })
    map.update({ track: TRACK, pins, onPinHover: hover, onPinSelect: select })

    for (const type of ['mouseenter', 'mouseleave', 'click']) {
      icons()[0]!.dispatchEvent(new MouseEvent(type))
    }

    expect(first).not.toHaveBeenCalled()
    expect(hover.mock.calls).toEqual([['5k'], [null]])
    expect(select.mock.calls).toEqual([['5k']])
  })

  it('draws the highlighted part over the faded track, and brings the track back', () => {
    const pins = [pin('5k')]
    const map = mount({ pins })
    const [icon] = icons()
    expect(lines()).toEqual([['#b42318', 4, 1]])

    map.update({ track: TRACK, pins, highlight: { points: [SOUTH, MIDDLE], color: '#b42318' } })

    expect(lines()).toEqual([
      ['#b42318', 4, 0.35],
      ['#ffffff', 10, 1],
      ['#b42318', 6, 1],
    ])
    // The pin under the pointer is not built again.
    expect(icons()[0]).toBe(icon)

    map.update({ track: TRACK, pins, highlight: null })

    expect(lines()).toEqual([['#b42318', 4, 1]])
  })

  it('keeps the lines of the other legs faded when a highlight ends', () => {
    const track: MapRenderOptions['track'] = {
      lines: [...TRACK.lines, { points: [NORTH, SOUTH], color: '#185fa5', muted: true }],
    }
    const map = mount({ track, highlight: { points: [SOUTH, MIDDLE], color: '#b42318' } })

    map.update({ track, highlight: null })

    expect(lines()).toEqual([
      ['#185fa5', 3, 0.35],
      ['#b42318', 4, 1],
    ])
  })
})
