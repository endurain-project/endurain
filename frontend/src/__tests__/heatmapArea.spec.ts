import { describe, expect, it } from 'vitest'

import type { HeatmapArea } from '@/features/heatmap/types'

import { covers, MAX_ZOOM, splitAtDateLine, toFetchArea } from '@/features/heatmap/utils/area'

/** The size of an area in Web Mercator pixels at its zoom, as the backend measures it. */
function areaSizePx(area: HeatmapArea): [number, number] {
  const world = 256 * 2 ** area.zoom
  const y = (lat: number) =>
    ((1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2) * world
  return [((area.east - area.west) / 360) * world, y(area.south) - y(area.north)]
}

/** A 1280 × 720 view around Lisbon at zoom 12. */
const LISBON = { zoom: 12, west: -9.255, south: 38.669, east: -9.035, north: 38.777 }

describe('toFetchArea', () => {
  it('pads the viewport on every side and snaps it to whole tiles', () => {
    const area = toFetchArea(LISBON)

    expect(area).not.toBeNull()
    expect(area?.zoom).toBe(12)
    expect(area?.west).toBeLessThan(LISBON.west)
    expect(area?.east).toBeGreaterThan(LISBON.east)
    expect(area?.south).toBeLessThan(LISBON.south)
    expect(area?.north).toBeGreaterThan(LISBON.north)
    const [width, height] = areaSizePx(area!)
    expect(width % 256).toBeCloseTo(0, 6)
    expect(height % 256).toBeCloseTo(0, 6)
  })

  it('gives nearby viewports the same area, so they share one fetch', () => {
    const nudged = { ...LISBON, west: LISBON.west + 0.001, east: LISBON.east + 0.001 }

    expect(toFetchArea(nudged)).toEqual(toFetchArea(LISBON))
  })

  it('stays inside the size the backend accepts for a large screen at every zoom', () => {
    for (let zoom = 0; zoom <= MAX_ZOOM; zoom++) {
      // A 3840 × 2160 screen centred on Lisbon, at this zoom.
      const degreesPerPx = 360 / (256 * 2 ** zoom)
      const viewport = {
        zoom,
        west: Math.max(-180, -9.1 - 1920 * degreesPerPx),
        east: Math.min(180, -9.1 + 1920 * degreesPerPx),
        south: Math.max(-85, 38.7 - 1080 * degreesPerPx * 0.78),
        north: Math.min(85, 38.7 + 1080 * degreesPerPx * 0.78),
      }

      const area = toFetchArea(viewport)

      expect(area).not.toBeNull()
      const [width, height] = areaSizePx(area!)
      expect(width).toBeLessThanOrEqual(8192 - 512)
      expect(height).toBeLessThanOrEqual(8192 - 512)
      expect(area!.north).toBeLessThanOrEqual(85.05112878)
      expect(area!.south).toBeGreaterThanOrEqual(-85.05112878)
    }
  })

  it.each([
    ['east', { zoom: 8, west: 179, south: -18.5, east: 182, north: -17 }],
    ['west', { zoom: 8, west: -182, south: -18.5, east: -179, north: -17 }],
  ])('keeps a viewport across the date line to the %s whole', (_, viewport) => {
    const area = toFetchArea(viewport)!

    expect(area.west).toBeLessThan(viewport.west)
    expect(area.east).toBeGreaterThan(viewport.east)
    expect(covers(area, viewport)).toBe(true)
  })

  it('keeps every copy of the world a wide screen shows at a low zoom', () => {
    const viewport = { zoom: 1, west: -300, south: -80, east: 300, north: 80 }

    const area = toFetchArea(viewport)!

    expect(covers(area, viewport)).toBe(true)
    expect(areaSizePx(area)[0]).toBeLessThanOrEqual(8192 - 512)
  })

  it('rounds a fractional zoom and keeps it in range', () => {
    expect(toFetchArea({ ...LISBON, zoom: 11.6 })?.zoom).toBe(12)
    expect(toFetchArea({ ...LISBON, zoom: 22 })?.zoom).toBe(MAX_ZOOM)
  })
})

describe('covers', () => {
  it('covers a viewport panned a little inside the area', () => {
    const area = toFetchArea(LISBON)!

    expect(covers(area, { ...LISBON, west: LISBON.west + 0.05, east: LISBON.east + 0.05 })).toBe(
      true,
    )
  })

  it('does not cover a viewport that left the area', () => {
    const area = toFetchArea(LISBON)!

    expect(covers(area, { ...LISBON, west: LISBON.west + 1, east: LISBON.east + 1 })).toBe(false)
  })

  it('does not cover the same place at another zoom', () => {
    const area = toFetchArea(LISBON)!

    expect(covers(area, { ...LISBON, zoom: 13 })).toBe(false)
  })

  it.each([
    ['north', { zoom: 3, west: -60, south: 60, east: 60, north: 86 }],
    ['south', { zoom: 3, west: -60, south: -86, east: 60, north: -60 }],
  ])('covers the viewport it was made for at the %s edge of the map', (_, viewport) => {
    expect(covers(toFetchArea(viewport)!, viewport)).toBe(true)
  })
})

describe('splitAtDateLine', () => {
  const ROWS = { zoom: 8, south: -19, north: -16 }

  it('leaves an area on the main copy of the world whole', () => {
    const area = { ...ROWS, west: 170, east: 179 }

    expect(splitAtDateLine(area)).toEqual([{ area, shifts: [0] }])
  })

  it('splits an area across the date line into its two sides', () => {
    expect(splitAtDateLine({ ...ROWS, west: 170, east: 190 })).toEqual([
      { area: { ...ROWS, west: 170, east: 180 }, shifts: [0] },
      { area: { ...ROWS, west: -180, east: -170 }, shifts: [360] },
    ])
    expect(splitAtDateLine({ ...ROWS, west: -190, east: -170 })).toEqual([
      { area: { ...ROWS, west: 170, east: 180 }, shifts: [-360] },
      { area: { ...ROWS, west: -180, east: -170 }, shifts: [0] },
    ])
  })

  it('reads the world once for an area wider than it, and draws it on every copy shown', () => {
    expect(splitAtDateLine({ zoom: 1, south: -80, north: 80, west: -400, east: 300 })).toEqual([
      {
        area: { zoom: 1, south: -80, north: 80, west: -180, east: 180 },
        shifts: [-360, 0, 360],
      },
    ])
  })
})
