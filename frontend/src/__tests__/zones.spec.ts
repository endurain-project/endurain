import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  EffectiveZones,
  TrainingSport,
  ZoneMethod,
  EffectiveZonesDto,
  ZoneSet,
  ZoneSetDto,
} from '@/features/training/types'

import { apiFetch } from '@/services/http'
import {
  createZoneSet,
  deleteZoneSet,
  fetchEffectiveZones,
  fetchZoneSets,
  mapEffectiveZones,
  mapZoneSet,
  replaceZoneSet,
} from '@/features/training/services/zones'
import { fetchEffectiveThresholds } from '@/features/training/services/thresholds'
import {
  ALLOWED_SPORTS_BY_METHOD,
  EDGE_BOUNDS,
  MAX_EDGES,
  METHODS_BY_KIND,
  MIN_EDGES,
  ZONE_KINDS,
  ZONE_PRESETS,
} from '@/features/training/constants'
import {
  absoluteEdges,
  checkEdges,
  matchPreset,
  presetsFor,
  wholeEdges,
  zoneLabel,
} from '@/features/training/utils/zoneEdges'
import {
  formatZoneRange,
  paceActivityType,
  zoneBounds,
  zoneUnit,
} from '@/features/training/utils/zoneFormat'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const ID = '00000000-0000-4000-8000-000000000003'

const zoneSetDto: ZoneSetDto = {
  id: ID,
  user_id: '00000000-0000-4000-8000-000000000007',
  version: 4,
  kind: 'heart_rate',
  sport: 'run',
  method: 'percent_threshold_hr',
  edges_percent: [85, 90, 95, 100, 103, 107],
}

const mappedZoneSet: ZoneSet = {
  id: ID,
  version: 4,
  kind: 'heart_rate',
  sport: 'run',
  method: 'percent_threshold_hr',
  edgesPercent: [85, 90, 95, 100, 103, 107],
}

describe('mapZoneSet', () => {
  it('maps the snake-cased DTO to the clean model', () => {
    expect(mapZoneSet(zoneSetDto)).toEqual(mappedZoneSet)
  })

  it('collapses an absent sport to null', () => {
    const { sport: _sport, ...withoutSport } = zoneSetDto
    expect(mapZoneSet(withoutSport).sport).toBeNull()
  })
})

describe('mapEffectiveZones', () => {
  it('maps each kind and collapses a kind with no zones to null', () => {
    const dto: EffectiveZonesDto = {
      date: '2026-03-10',
      sport: 'run',
      heart_rate: {
        method: 'percent_max_hr',
        edges_percent: [60, 70, 80, 90],
        is_default: true,
        zone_set_id: null,
        edges: [108, 126, 144, 162],
      },
      power: {
        method: 'percent_ftp',
        edges_percent: [56, 76, 91, 106, 121, 151],
        is_default: false,
        zone_set_id: ID,
      },
    }

    const expected: Record<string, EffectiveZones | null> = {
      heart_rate: {
        method: 'percent_max_hr',
        edgesPercent: [60, 70, 80, 90],
        isDefault: true,
        zoneSetId: null,
        edges: [108, 126, 144, 162],
      },
      power: {
        method: 'percent_ftp',
        edgesPercent: [56, 76, 91, 106, 121, 151],
        isDefault: false,
        zoneSetId: ID,
        edges: null,
      },
      pace: null,
    }
    expect(mapEffectiveZones(dto)).toEqual(expected)
  })
})

describe('zone service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('reads every page of the zone sets and maps them', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({ items: [zoneSetDto], next: 2 })
      .mockResolvedValueOnce({ items: [{ ...zoneSetDto, id: 'b' }], next: null })

    const result = await fetchZoneSets()

    expect(apiFetch).toHaveBeenCalledTimes(2)
    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      '/training/zone-sets?num_records=200&page_number=1',
      expect.objectContaining({ signal: undefined }),
    )
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      '/training/zone-sets?num_records=200&page_number=2',
      expect.objectContaining({ signal: undefined }),
    )
    expect(result.map((set) => set.id)).toEqual([ID, 'b'])
  })

  it('reads the effective zones for all sports without a sport parameter', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ date: '2026-03-10' })

    await fetchEffectiveZones(null)

    expect(apiFetch).toHaveBeenCalledWith('/training/zone-sets/effective', { signal: undefined })
  })

  it('reads the effective zones for one sport', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ date: '2026-03-10' })

    await fetchEffectiveZones('swim')

    expect(apiFetch).toHaveBeenCalledWith('/training/zone-sets/effective?sport=swim', {
      signal: undefined,
    })
  })

  it('reads the effective thresholds for one sport', async () => {
    vi.mocked(apiFetch).mockResolvedValue({ date: '2026-03-10' })

    await fetchEffectiveThresholds(undefined, 'bike')

    expect(apiFetch).toHaveBeenCalledWith('/training/thresholds/effective?sport=bike', {
      signal: undefined,
    })
  })

  it('creates a zone set idempotently with the snake-cased body', async () => {
    vi.mocked(apiFetch).mockResolvedValue(zoneSetDto)

    const created = await createZoneSet({
      kind: 'heart_rate',
      sport: 'run',
      method: 'percent_threshold_hr',
      edgesPercent: [85, 90, 95, 100, 103, 107],
    })

    expect(apiFetch).toHaveBeenCalledWith('/training/zone-sets', {
      method: 'POST',
      body: JSON.stringify({
        kind: 'heart_rate',
        sport: 'run',
        method: 'percent_threshold_hr',
        edges_percent: [85, 90, 95, 100, 103, 107],
      }),
      idempotent: true,
    })
    expect(created).toEqual(mappedZoneSet)
  })

  it('replaces a zone set with PUT guarded by If-Match, sending only the method and edges', async () => {
    vi.mocked(apiFetch).mockResolvedValue(zoneSetDto)

    await replaceZoneSet(ID, { method: 'percent_max_hr', edgesPercent: [60, 70, 80, 90] }, 4)

    expect(apiFetch).toHaveBeenCalledWith(`/training/zone-sets/${ID}`, {
      method: 'PUT',
      headers: { 'If-Match': '"4"' },
      body: JSON.stringify({ method: 'percent_max_hr', edges_percent: [60, 70, 80, 90] }),
    })
  })

  it('deletes a zone set via a void DELETE guarded by If-Match', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteZoneSet(ID, 6)

    expect(apiFetch).toHaveBeenCalledWith(`/training/zone-sets/${ID}`, {
      method: 'DELETE',
      headers: { 'If-Match': '"6"' },
      responseType: 'void',
    })
  })
})

describe('zone constants', () => {
  it('lists the three kinds, each with at least one method', () => {
    expect(ZONE_KINDS).toEqual(['heart_rate', 'power', 'pace'])
    for (const kind of ZONE_KINDS) {
      expect(METHODS_BY_KIND[kind].length).toBeGreaterThan(0)
    }
  })

  it('allows power zones for all sports, run and bike', () => {
    expect(ALLOWED_SPORTS_BY_METHOD.percent_ftp).toEqual([null, 'run', 'bike'])
  })

  it('allows pace zones only for the sports with a pace threshold', () => {
    expect(ALLOWED_SPORTS_BY_METHOD.percent_threshold_pace).toEqual(['run'])
    expect(ALLOWED_SPORTS_BY_METHOD.percent_css).toEqual(['swim'])
  })

  it('allows heart-rate reserve the sports max heart rate allows', () => {
    expect(ALLOWED_SPORTS_BY_METHOD.percent_hrr).toEqual(ALLOWED_SPORTS_BY_METHOD.percent_max_hr)
  })

  it('has between two and nine edges, and presets that fit them', () => {
    expect(MIN_EDGES).toBe(2)
    expect(MAX_EDGES).toBe(9)
    const lengths = ZONE_PRESETS.map((preset) => preset.edges.length)

    expect(Math.min(...lengths)).toBeGreaterThanOrEqual(MIN_EDGES)
    expect(Math.max(...lengths)).toBeLessThanOrEqual(MAX_EDGES)
  })

  it('has every preset pass the same check the form applies', () => {
    expect(ZONE_PRESETS.map((preset) => checkEdges(preset.method, preset.edges))).toEqual(
      ZONE_PRESETS.map(() => null),
    )
  })

  it('has no two presets with the same method and edges', () => {
    const keys = ZONE_PRESETS.map((preset) => `${preset.method}:${preset.edges.join(',')}`)

    expect(new Set(keys).size).toBe(keys.length)
  })
})

describe('presetsFor', () => {
  const ids = (method: ZoneMethod, sport: TrainingSport | null) =>
    presetsFor(method, sport).map((preset) => preset.id)

  it('offers Standard for max heart rate and heart-rate reserve in every sport', () => {
    expect(ids('percent_max_hr', null)).toEqual(['standard_max_hr'])
    expect(ids('percent_hrr', 'run')).toEqual(['standard_hrr'])
    expect(presetsFor('percent_max_hr', null)[0]?.edges).toEqual([60, 70, 80, 90])
  })

  it('puts Friel (bike) first for bike and Friel (run) first elsewhere, offering both', () => {
    expect(ids('percent_threshold_hr', 'bike')).toEqual(['friel_bike_hr', 'friel_run_hr'])
    expect(ids('percent_threshold_hr', 'run')).toEqual(['friel_run_hr', 'friel_bike_hr'])
    expect(ids('percent_threshold_hr', null)).toEqual(['friel_run_hr', 'friel_bike_hr'])
    expect(presetsFor('percent_threshold_hr', 'bike')[0]?.edges).toEqual([
      81, 90, 94, 100, 103, 107,
    ])
  })

  it('puts Stryd first for run and Coggan first for bike and all sports', () => {
    expect(ids('percent_ftp', 'run')).toEqual(['stryd', 'coggan'])
    expect(ids('percent_ftp', 'bike')).toEqual(['coggan', 'stryd'])
    expect(ids('percent_ftp', null)).toEqual(['coggan', 'stryd'])
    expect(presetsFor('percent_ftp', 'run')[0]?.edges).toEqual([80, 90, 100, 115])
    expect(presetsFor('percent_ftp', 'bike')[0]?.edges).toEqual([56, 76, 91, 106, 121, 151])
  })

  it('gives Friel for pace and none for critical swim speed', () => {
    expect(presetsFor('percent_threshold_pace', 'run')[0]?.edges).toEqual([
      129, 113, 105, 100, 96, 89,
    ])
    expect(presetsFor('percent_css', 'swim')).toEqual([])
  })
})

describe('matchPreset', () => {
  it('matches a method and exactly its edges', () => {
    expect(matchPreset('percent_ftp', [56, 76, 91, 106, 121, 151])?.id).toBe('coggan')
    expect(matchPreset('percent_ftp', [80, 90, 100, 115])?.id).toBe('stryd')
    expect(matchPreset('percent_threshold_hr', [81, 90, 94, 100, 103, 107])?.id).toBe(
      'friel_bike_hr',
    )
  })

  it('matches descending pace edges in order', () => {
    expect(matchPreset('percent_threshold_pace', [129, 113, 105, 100, 96, 89])?.id).toBe(
      'friel_pace',
    )
    expect(matchPreset('percent_threshold_pace', [89, 96, 100, 105, 113, 129])).toBeNull()
  })

  it('tells the same edges apart by method', () => {
    expect(matchPreset('percent_max_hr', [60, 70, 80, 90])?.id).toBe('standard_max_hr')
    expect(matchPreset('percent_hrr', [60, 70, 80, 90])?.id).toBe('standard_hrr')
  })

  it('returns null for custom edges, a prefix of a preset and a method with no preset', () => {
    expect(matchPreset('percent_max_hr', [60, 70, 80, 91])).toBeNull()
    expect(matchPreset('percent_ftp', [80, 90, 100])).toBeNull()
    expect(matchPreset('percent_css', [80, 90, 100, 115])).toBeNull()
  })
})

describe('zoneLabel', () => {
  it('numbers the zones and names none without a preset', () => {
    expect(zoneLabel(null, 1)).toEqual({ label: '1', nameKey: null })
    expect(zoneLabel(null, 7)).toEqual({ label: '7', nameKey: null })
  })

  it('names the zones of Coggan, Stryd and the standard max heart-rate preset', () => {
    expect(zoneLabel(matchPreset('percent_ftp', [56, 76, 91, 106, 121, 151]), 1)).toEqual({
      label: '1',
      nameKey: 'training.zones.zoneName.coggan.1',
    })
    expect(zoneLabel(matchPreset('percent_ftp', [80, 90, 100, 115]), 5)).toEqual({
      label: '5',
      nameKey: 'training.zones.zoneName.stryd.5',
    })
    expect(zoneLabel(matchPreset('percent_max_hr', [60, 70, 80, 90]), 3)).toEqual({
      label: '3',
      nameKey: 'training.zones.zoneName.standard_max_hr.3',
    })
  })

  it('names no zone of the heart-rate reserve preset', () => {
    expect(zoneLabel(matchPreset('percent_hrr', [60, 70, 80, 90]), 2)).toEqual({
      label: '2',
      nameKey: null,
    })
  })

  it('numbers the Friel zones 1 to 4, 5a, 5b and 5c, without names', () => {
    for (const preset of [
      matchPreset('percent_threshold_hr', [85, 90, 95, 100, 103, 107]),
      matchPreset('percent_threshold_hr', [81, 90, 94, 100, 103, 107]),
      matchPreset('percent_threshold_pace', [129, 113, 105, 100, 96, 89]),
    ]) {
      expect([1, 2, 3, 4, 5, 6, 7].map((zone) => zoneLabel(preset, zone))).toEqual(
        ['1', '2', '3', '4', '5a', '5b', '5c'].map((label) => ({ label, nameKey: null })),
      )
    }
  })
})

describe('wholeEdges', () => {
  it('returns the edges when every one is a whole number', () => {
    expect(wholeEdges([60, 70, 80, 90])).toEqual([60, 70, 80, 90])
  })

  it('returns null when an edge is blank or has a fraction', () => {
    expect(wholeEdges([60, null, 80])).toBeNull()
    expect(wholeEdges([60, 70.5, 80])).toBeNull()
  })
})

describe('checkEdges', () => {
  it('accepts strictly increasing edges within bounds', () => {
    expect(checkEdges('percent_max_hr', [60, 70, 80, 90])).toBeNull()
  })

  it('refuses an incomplete list', () => {
    expect(checkEdges('percent_max_hr', [60, null, 80, 90])).toBe('incomplete')
  })

  it('refuses an edge that is not a whole number, even in an incomplete list', () => {
    expect(checkEdges('percent_max_hr', [60, 70.5, 80, 90])).toBe('whole')
    expect(checkEdges('percent_max_hr', [60, 70.5, null, 90])).toBe('whole')
  })

  it('refuses an edge outside the method bounds', () => {
    const [, maxHr] = EDGE_BOUNDS.percent_max_hr
    expect(checkEdges('percent_max_hr', [60, 70, 80, maxHr + 1])).toBe('bounds')
    expect(checkEdges('percent_max_hr', [0, 70, 80, 90])).toBe('bounds')
    expect(checkEdges('percent_ftp', [56, 76, 91, 106, 121, 301])).toBe('bounds')
    expect(checkEdges('percent_ftp', [56, 76, 91, 106, 121, 300])).toBeNull()
  })

  it('refuses edges that do not strictly increase, equal ones included', () => {
    expect(checkEdges('percent_ftp', [56, 76, 76, 106])).toBe('increasing')
    expect(checkEdges('percent_ftp', [76, 56, 91])).toBe('increasing')
  })

  it('requires pace edges to strictly decrease', () => {
    expect(checkEdges('percent_threshold_pace', [129, 113, 105])).toBeNull()
    expect(checkEdges('percent_threshold_pace', [89, 96, 100])).toBe('decreasing')
    expect(checkEdges('percent_css', [105, 105, 100])).toBe('decreasing')
  })
})

describe('absoluteEdges', () => {
  it('multiplies a max heart rate by the percentages', () => {
    expect(absoluteEdges('percent_max_hr', [60, 70, 80, 90], { max_hr: 190 })).toEqual([
      114, 133, 152, 171,
    ])
  })

  it('adds a share of the reserve to the resting heart rate', () => {
    expect(absoluteEdges('percent_hrr', [50, 60], { max_hr: 190, resting_hr: 50 })).toEqual([
      120, 134,
    ])
  })

  it('gives nothing when the max is not above the resting heart rate', () => {
    expect(absoluteEdges('percent_hrr', [50, 60], { max_hr: 50, resting_hr: 50 })).toBeNull()
    expect(absoluteEdges('percent_hrr', [50, 60], { max_hr: 40, resting_hr: 50 })).toBeNull()
  })

  it('multiplies a threshold heart rate and an FTP by the percentages', () => {
    expect(absoluteEdges('percent_threshold_hr', [85, 100], { threshold_hr: 160 })).toEqual([
      136, 160,
    ])
    expect(absoluteEdges('percent_ftp', [56, 106], { ftp: 250 })).toEqual([140, 265])
  })

  it('turns pace percentages into ascending speeds in metres per second', () => {
    // threshold pace 300 s/km: 120 % is 360 s/km, 100 % is 300 s/km.
    const speeds = absoluteEdges('percent_threshold_pace', [120, 100, 90], { threshold_pace: 300 })

    expect(speeds).not.toBeNull()
    expect(speeds![0]).toBeCloseTo(1000 / 360)
    expect(speeds![1]).toBeCloseTo(1000 / 300)
    expect(speeds![2]).toBeCloseTo(1000 / 270)
    expect(speeds![0]!).toBeLessThan(speeds![1]!)
    expect(speeds![1]!).toBeLessThan(speeds![2]!)
  })

  it('turns css percentages into ascending speeds from a pace per 100 m', () => {
    // css 90 s/100 m: 110 % is 99 s/100 m, 100 % is 90 s/100 m.
    const speeds = absoluteEdges('percent_css', [110, 100], { css: 90 })

    expect(speeds![0]).toBeCloseTo(100 / 99)
    expect(speeds![1]).toBeCloseTo(100 / 90)
  })

  it('gives nothing when an anchor is unknown', () => {
    expect(absoluteEdges('percent_ftp', [56, 106], { ftp: null })).toBeNull()
    expect(absoluteEdges('percent_ftp', [56, 106], {})).toBeNull()
    expect(absoluteEdges('percent_hrr', [50, 60], { max_hr: 190 })).toBeNull()
  })
})

describe('zone formatting', () => {
  it('builds one bound per zone from the edges', () => {
    expect(zoneBounds([100, 120])).toEqual([
      { zone: 1, low: null, high: 100 },
      { zone: 2, low: 100, high: 120 },
      { zone: 3, low: 120, high: null },
    ])
  })

  it('formats heart-rate and power ranges as whole numbers', () => {
    const [first, second, , last] = zoneBounds([102.6, 118.2, 153])

    expect(formatZoneRange('heart_rate', first!, null, 'metric')).toBe('< 103')
    expect(formatZoneRange('power', second!, null, 'metric')).toBe('103 - 118')
    expect(formatZoneRange('heart_rate', last!, null, 'metric')).toBe('≥ 153')
  })

  it('formats pace ranges in the sport pace unit, slowest first', () => {
    // 2.5 m/s is 6:40 per km and 4 m/s is 4:10 per km.
    const [first, second, last] = zoneBounds([2.5, 4])

    expect(formatZoneRange('pace', first!, 'run', 'metric')).toBe('> 6:40')
    expect(formatZoneRange('pace', second!, 'run', 'metric')).toBe('6:40 - 4:10')
    expect(formatZoneRange('pace', last!, 'run', 'metric')).toBe('≤ 4:10')
  })

  it('picks the unit of each kind', () => {
    expect(zoneUnit('heart_rate', null, 'metric')).toBe('bpm')
    expect(zoneUnit('power', 'bike', 'metric')).toBe('w')
    expect(zoneUnit('pace', 'run', 'metric')).toBe('minPerKm')
    expect(zoneUnit('pace', 'run', 'imperial')).toBe('minPerMi')
    expect(zoneUnit('pace', 'swim', 'metric')).toBe('minPer100m')
    expect(zoneUnit('pace', 'swim', 'imperial')).toBe('minPer100yd')
  })

  it('maps a sport to the activity type that paces it as the thresholds page does', () => {
    expect(paceActivityType('swim')).toBe('lap_swimming')
    expect(paceActivityType('run')).toBe('run')
    expect(paceActivityType(null)).toBe('run')
  })
})
