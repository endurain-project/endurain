import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { DefaultGearDto } from '@/features/profile/types'

import { apiFetch } from '@/services/http'
import { fetchGearsByType } from '@/features/gears/services/gears'
import {
  fetchDefaultGear,
  mapDefaultGear,
  toDefaultGearWire,
  updateDefaultGear,
} from '@/features/profile/services/defaultGear'
import { DEFAULT_GEAR_GROUPS, DEFAULT_GEAR_TYPES } from '@/features/profile/utils/defaultGearFields'
import { activityTypeGearTypes } from '@/features/activities/utils/activityType'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

const RUN_SHOES = '00000000-0000-4000-8000-000000000010'
const TREADMILL = '00000000-0000-4000-8000-000000000011'
const ROAD_BIKE = '00000000-0000-4000-8000-000000000020'

/** Builds a default-gear wire payload, overridable per case. */
function makeDefaultGearDto(overrides: Partial<DefaultGearDto> = {}): DefaultGearDto {
  return {
    id: '00000000-0000-4000-8000-000000000001',
    user_id: '00000000-0000-4000-8000-000000000005',
    version: 3,
    assignments: [
      { activity_type: 'treadmill_run', gear_ids: [RUN_SHOES, TREADMILL] },
      { activity_type: 'ride', gear_ids: [ROAD_BIKE] },
    ],
    ...overrides,
  }
}

describe('mapDefaultGear', () => {
  it('keys the default gear of each activity type by that type', () => {
    expect(mapDefaultGear(makeDefaultGearDto())).toEqual({
      id: '00000000-0000-4000-8000-000000000001',
      userId: '00000000-0000-4000-8000-000000000005',
      version: 3,
      assignments: { treadmill_run: [RUN_SHOES, TREADMILL], ride: [ROAD_BIKE] },
    })
  })

  it('reads a payload without assignments as no default gear', () => {
    const { assignments: _assignments, ...dto } = makeDefaultGearDto()
    expect(mapDefaultGear(dto).assignments).toEqual({})
  })
})

describe('toDefaultGearWire', () => {
  it('round-trips every assignment and leaves out the record, user id and version', () => {
    const { assignments } = makeDefaultGearDto()

    expect(toDefaultGearWire(mapDefaultGear(makeDefaultGearDto()))).toEqual({ assignments })
  })

  it('sends an empty list for an activity type whose default is cleared', () => {
    const gear = { ...mapDefaultGear(makeDefaultGearDto()), assignments: { ride: [] } }
    expect(toDefaultGearWire(gear)).toEqual({
      assignments: [{ activity_type: 'ride', gear_ids: [] }],
    })
  })
})

describe('default gear service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('fetchDefaultGear reads the endpoint and maps the response', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(makeDefaultGearDto())
    const gear = await fetchDefaultGear()
    expect(apiFetch).toHaveBeenCalledWith('/profile/default-gear', { signal: undefined })
    expect(gear?.assignments.ride).toEqual([ROAD_BIKE])
  })

  it('fetchDefaultGear returns null when no record exists', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(null)
    expect(await fetchDefaultGear()).toBeNull()
  })

  it('updateDefaultGear PATCHes the snake-cased body, guarded by If-Match', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(makeDefaultGearDto())
    })

    await updateDefaultGear({
      ...mapDefaultGear(makeDefaultGearDto()),
      assignments: { hike: [RUN_SHOES], ride: [] },
    })

    expect(apiFetch).toHaveBeenCalledWith(
      '/profile/default-gear',
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"3"' } }),
    )
    expect(JSON.parse(body as string)).toEqual({
      assignments: [
        { activity_type: 'hike', gear_ids: [RUN_SHOES] },
        { activity_type: 'ride', gear_ids: [] },
      ],
    })
  })

  it('fetchGearsByType reads the gear-type endpoint', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [
        {
          id: '00000000-0000-4000-8000-000000000010',
          user_id: '00000000-0000-4000-8000-000000000005',
          gear_type: 'shoes',
          nickname: 'Trail shoes',
          version: 1,
        },
      ],
      total: 1,
    })
    const gears = await fetchGearsByType('shoes')
    expect(apiFetch).toHaveBeenCalledWith('/gears?gear_type=shoes&num_records=200&page_number=1', {
      signal: undefined,
    })
    expect(gears).toHaveLength(1)
    expect(gears[0]?.nickname).toBe('Trail shoes')
  })
})

describe('default gear field config', () => {
  it('lists every activity type that takes gear exactly once', () => {
    const types = DEFAULT_GEAR_GROUPS.flatMap((group) => group.activityTypes)
    expect(new Set(types).size).toBe(types.length)
    expect(types.filter((type) => activityTypeGearTypes(type).length === 0)).toEqual([])
    expect(types).toHaveLength(33)
  })

  it('prefetches exactly the distinct gear types it uses, the treadmill and bike trainer included', () => {
    expect(Array.from(DEFAULT_GEAR_TYPES).sort()).toEqual([
      'bike',
      'bike_trainer',
      'racquet',
      'shoes',
      'ski',
      'snowboard',
      'treadmill',
      'water_sports_board',
      'wetsuit',
      'windsurf',
    ])
  })
})
