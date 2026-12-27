import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { h } from 'vue'

import type { MapPin, MapRenderOptions } from '@/composables/useMapProvider'

import { createLeafletMapProvider } from '@/providers/leafletMapProvider'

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

describe('pins and the highlight of a Leaflet map', () => {
  let target: HTMLElement

  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(600)
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(400)
    target = document.createElement('div')
  })

  afterEach(() => vi.restoreAllMocks())

  const mount = (options: Partial<MapRenderOptions> = {}) =>
    createLeafletMapProvider({
      tileUrl: 'https://tiles.test/{z}/{x}/{y}.png',
      attribution: '',
    }).mount(target, { track: TRACK, ...options })
  const icons = () => [...target.querySelectorAll<HTMLElement>('.leaflet-marker-icon')]
  /** The stroke, width and opacity of each line, bottom first; the end markers are filled. */
  const lines = () =>
    [...target.querySelectorAll('path[fill="none"]')].map((path) =>
      ['stroke', 'stroke-width', 'stroke-opacity'].map((name) => path.getAttribute(name)),
    )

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

  it('reports the pin that is pointed at, left and clicked to the current handlers', () => {
    const first = vi.fn<(id: string | null) => void>()
    const hover = vi.fn<(id: string | null) => void>()
    const select = vi.fn<(id: string) => void>()
    const pins = [pin('5k')]
    const map = mount({ pins, onPinHover: first })
    map.update({ track: TRACK, pins, onPinHover: hover, onPinSelect: select })

    for (const type of ['mouseover', 'mouseout', 'click']) {
      icons()[0]!.dispatchEvent(new MouseEvent(type, { bubbles: true }))
    }

    expect(first).not.toHaveBeenCalled()
    expect(hover.mock.calls).toEqual([['5k'], [null]])
    expect(select.mock.calls).toEqual([['5k']])
  })

  it('draws the highlighted part over the faded track, and brings the track back', () => {
    document.documentElement.style.setProperty('--card', '#ffffff')
    const pins = [pin('5k')]
    const map = mount({ pins })
    const [icon] = icons()
    expect(lines()).toEqual([['#b42318', '4', '1']])

    map.update({ track: TRACK, pins, highlight: { points: [SOUTH, MIDDLE], color: '#b42318' } })

    expect(lines()).toEqual([
      ['#b42318', '4', '0.35'],
      ['#ffffff', '10', '1'],
      ['#b42318', '6', '1'],
    ])
    // The end markers stay on top, and the pin under the pointer is not built again.
    const paths = [...target.querySelectorAll('path')]
    expect(paths.slice(-2).every((path) => path.getAttribute('fill') !== 'none')).toBe(true)
    expect(icons()[0]).toBe(icon)

    map.update({ track: TRACK, pins, highlight: null })

    expect(lines()).toEqual([['#b42318', '4', '1']])
    document.documentElement.style.removeProperty('--card')
  })

  it('keeps the lines of the other legs faded when a highlight ends', () => {
    const track: MapRenderOptions['track'] = {
      lines: [...TRACK.lines, { points: [NORTH, SOUTH], color: '#185fa5', muted: true }],
    }
    const map = mount({ track, highlight: { points: [SOUTH, MIDDLE], color: '#b42318' } })

    map.update({ track, highlight: null })

    expect(lines()).toEqual([
      ['#185fa5', '3', '0.35'],
      ['#b42318', '4', '1'],
    ])
  })
})
