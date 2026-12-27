import { beforeEach, describe, expect, it, vi } from 'vitest'

import { apiFetch } from '@/services/http'
import { fetchHeatmap, heatmapSearch, mapHeatmap } from '@/features/heatmap/services/heatmap'
import { hasUsableDates } from '@/features/heatmap/utils/filters'
import { toHeatPoints } from '@/features/heatmap/utils/weight'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const AREA = { zoom: 12, west: -9.5, south: 38.5, east: -8.9, north: 38.9 }
const NO_FILTERS = { scope: 'mine', type: null, startDate: null, endDate: null } as const

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

describe('heatmapSearch', () => {
  it('sends the area and leaves out absent filters', () => {
    const search = new URLSearchParams(heatmapSearch(AREA, NO_FILTERS))

    expect(Object.fromEntries(search)).toEqual({
      zoom: '12',
      west: '-9.5',
      south: '38.5',
      east: '-8.9',
      north: '38.9',
      scope: 'mine',
    })
  })

  it('sends the scope, the type and the dates when set', () => {
    const search = new URLSearchParams(
      heatmapSearch(AREA, {
        scope: 'visible',
        type: 'ride',
        startDate: '2026-01-01',
        endDate: '2026-06-30',
      }),
    )

    expect(search.get('scope')).toBe('visible')
    expect(search.get('type')).toBe('ride')
    expect(search.get('start_date')).toBe('2026-01-01')
    expect(search.get('end_date')).toBe('2026-06-30')
  })
})

describe('mapHeatmap', () => {
  it('maps the cells, the largest count and the bounds', () => {
    expect(
      mapHeatmap({
        zoom: 12,
        cell_size_px: 8,
        max_count: 3,
        bounds: { south: 38.6, west: -9.2, north: 38.8, east: -9.0 },
        cells: [{ latitude: 38.7, longitude: -9.1, count: 3 }],
      }),
    ).toEqual({
      cells: [{ lat: 38.7, lng: -9.1, count: 3 }],
      cellSizePx: 8,
      maxCount: 3,
      bounds: [
        [38.6, -9.2],
        [38.8, -9.0],
      ],
    })
  })

  it('keeps null bounds when no route matches', () => {
    expect(
      mapHeatmap({ zoom: 3, cell_size_px: 8, max_count: 0, bounds: null, cells: [] }).bounds,
    ).toBeNull()
  })
})

describe('fetchHeatmap', () => {
  it('reads the heatmap route with the area and filters', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      zoom: 12,
      cell_size_px: 8,
      max_count: 0,
      bounds: null,
      cells: [],
    })

    await fetchHeatmap(AREA, { ...NO_FILTERS, type: 'run' })

    const [path] = vi.mocked(apiFetch).mock.calls[0]!
    expect(path).toMatch(/^\/activities\/heatmap\?/)
    expect(new URLSearchParams(path.split('?')[1]).get('type')).toBe('run')
  })
})

describe('fetchHeatmap across the date line', () => {
  it('reads each side and keeps every cell on the main copy of the world', async () => {
    const bounds = { west: -179.9, south: -18.2, east: 179.9, north: -17.1 }
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({
        zoom: 8,
        cell_size_px: 8,
        max_count: 2,
        bounds,
        cells: [{ latitude: -17.5, longitude: 179.5, count: 2 }],
      })
      .mockResolvedValueOnce({
        zoom: 8,
        cell_size_px: 8,
        max_count: 5,
        bounds,
        cells: [{ latitude: -17.6, longitude: -179.5, count: 5 }],
      })

    const heatmap = await fetchHeatmap(
      { zoom: 8, south: -19, north: -16, west: 170, east: 190 },
      NO_FILTERS,
    )

    const boxes = vi.mocked(apiFetch).mock.calls.map(([path]) => {
      const search = new URLSearchParams(path.split('?')[1])
      return [Number(search.get('west')), Number(search.get('east'))]
    })
    expect(boxes).toEqual([
      [170, 180],
      [-180, -170],
    ])
    expect(heatmap).toEqual({
      cells: [
        { lat: -17.5, lng: 179.5, count: 2 },
        { lat: -17.6, lng: -179.5, count: 5 },
      ],
      cellSizePx: 8,
      maxCount: 5,
      bounds: [
        [-18.2, -179.9],
        [-17.1, 179.9],
      ],
    })
  })
})

describe('fetchHeatmap wider than the world', () => {
  it('counts each cell once, whatever the number of copies of the world shown', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      zoom: 1,
      cell_size_px: 8,
      max_count: 3,
      bounds: null,
      cells: [{ latitude: 38.7, longitude: -9.1, count: 3 }],
    })

    const heatmap = await fetchHeatmap(
      { zoom: 1, south: -80, north: 80, west: -400, east: 300 },
      NO_FILTERS,
    )

    expect(heatmap.cells).toEqual([{ lat: 38.7, lng: -9.1, count: 3 }])
  })
})

describe('toHeatPoints', () => {
  it('weights cells on a logarithmic scale up to 1', () => {
    const points = toHeatPoints(
      [
        { lat: 1, lng: 2, count: 1 },
        { lat: 3, lng: 4, count: 100 },
      ],
      100,
    )

    expect(points[1]).toEqual({ lat: 3, lng: 4, weight: 1 })
    // One visit is far more than 1/100 of the brightest place.
    expect(points[0]!.weight).toBe(0.25)
  })

  it('weights ten visits halfway between one and a hundred', () => {
    const [point] = toHeatPoints([{ lat: 1, lng: 2, count: 10 }], 100)

    expect(point!.weight).toBeCloseTo((0.25 + 1) / 2, 10)
  })

  it('draws places visited once at full weight when no place was visited more', () => {
    expect(toHeatPoints([{ lat: 1, lng: 2, count: 1 }], 1)[0]!.weight).toBe(1)
  })

  it('draws nothing when there are no cells', () => {
    expect(toHeatPoints([], 0)).toEqual([])
  })
})

describe('hasUsableDates', () => {
  it.each([
    [null, null, true],
    ['2026-01-01', null, true],
    ['2026-01-01', '2026-01-01', true],
    ['1900-01-01', '2026-01-01', true],
    ['2026-05-01', '2026-04-01', false],
    // What a date field holds while the year is being typed.
    ['0020-05-01', null, false],
    [null, '0202-05-01', false],
    [null, '9999-01-01', false],
  ])('for %s to %s is %s', (startDate, endDate, usable) => {
    expect(hasUsableDates({ startDate, endDate })).toBe(usable)
  })
})
