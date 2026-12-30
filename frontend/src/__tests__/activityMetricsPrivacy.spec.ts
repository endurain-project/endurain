import { describe, expect, it } from 'vitest'

import { buildActivityMetrics, formatLapTempo } from '@/features/activities/utils/metrics'
import {
  buildMetricVisibility,
  canViewField,
  hasHiddenFields,
  isActivityOwner,
  streamMetricVisibility,
} from '@/features/activities/utils/privacy'

import { makeActivity, NO_PRIVACY, userUuid } from './fixtures/activity'

describe('isActivityOwner', () => {
  it('matches the owner only when ids align and a viewer is present', () => {
    const activity = makeActivity({ userId: userUuid(7) })
    expect(isActivityOwner(activity, userUuid(7))).toBe(true)
    expect(isActivityOwner(activity, userUuid(8))).toBe(false)
    expect(isActivityOwner(activity, null)).toBe(false)
  })
})

describe('canViewField', () => {
  it('lets the owner see hidden fields but hides them from others', () => {
    const activity = makeActivity({ userId: userUuid(7), privacy: { ...NO_PRIVACY, hideHr: true } })
    expect(canViewField(activity, 'hideHr', userUuid(7))).toBe(true)
    expect(canViewField(activity, 'hideHr', userUuid(8))).toBe(false)
    expect(canViewField(activity, 'hideHr', null)).toBe(false)
  })

  it('shows non-hidden fields to everyone', () => {
    const activity = makeActivity({ userId: userUuid(7) })
    expect(canViewField(activity, 'hidePower', userUuid(8))).toBe(true)
  })
})

describe('buildMetricVisibility', () => {
  it('shows everything to the owner', () => {
    const activity = makeActivity({ userId: userUuid(7), privacy: { ...NO_PRIVACY, hideHr: true } })
    expect(buildMetricVisibility(activity, userUuid(7)).hr).toBe(true)
  })

  it('respects hide flags for non-owners', () => {
    const activity = makeActivity({ userId: userUuid(7), privacy: { ...NO_PRIVACY, hideHr: true } })
    const visibility = buildMetricVisibility(activity, userUuid(8))
    expect(visibility.hr).toBe(false)
    expect(visibility.pace).toBe(true)
  })
})

describe('streamMetricVisibility', () => {
  it('always shows temperature and gates hr by its flag', () => {
    const activity = makeActivity({ userId: userUuid(7), privacy: { ...NO_PRIVACY, hideHr: true } })
    const visible = streamMetricVisibility(activity, userUuid(8))
    expect(visible('temperature')).toBe(true)
    expect(visible('hr')).toBe(false)
    expect(visible('pace')).toBe(true)
  })
})

describe('hasHiddenFields', () => {
  it('detects any enabled hide flag', () => {
    expect(hasHiddenFields(makeActivity())).toBe(false)
    expect(hasHiddenFields(makeActivity({ privacy: { ...NO_PRIVACY, hideMap: true } }))).toBe(true)
  })
})

describe('buildActivityMetrics', () => {
  const visible = {
    pace: true,
    speed: true,
    hr: true,
    power: true,
    cadence: true,
    elevation: true,
  }

  it('shows a curated set of six running stats (distance/time/pace/power/elevation/calories)', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'run', averagePower: 250 }),
      'metric',
      visible,
    )
    const keys = tiles.map((tile) => tile.key)
    expect(keys).toEqual(['distance', 'time', 'pace', 'avgPower', 'elevationGain', 'calories'])
  })

  it('shows speed (not pace) for cycling and caps at six', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'ride', averageSpeed: 8, averagePower: 200, pace: null }),
      'metric',
      visible,
    )
    const keys = tiles.map((tile) => tile.key)
    expect(keys).toEqual(['distance', 'time', 'elevationGain', 'avgPower', 'avgSpeed', 'calories'])
  })

  it.each([
    ['run', ['distance', 'time', 'pace', 'elevationGain', 'avgHr', 'calories']],
    ['ride', ['distance', 'time', 'elevationGain', 'avgSpeed', 'avgHr', 'calories']],
  ] as const)('gives heart rate the room a %s without power leaves', (activityType, expected) => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType, averagePower: null, averageSpeed: 8 }),
      'metric',
      visible,
    )
    expect(tiles.map((tile) => tile.key)).toEqual(expected)
  })

  it('shows maximum heart rate too when there is room for both', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'run', averagePower: null, calories: null }),
      'metric',
      visible,
    )
    expect(tiles.map((tile) => tile.key)).toEqual([
      'distance',
      'time',
      'pace',
      'elevationGain',
      'avgHr',
      'maxHr',
    ])
  })

  describe('of a pool swim', () => {
    const swim = {
      activityType: 'lap_swimming',
      totalTimerTime: 1957,
      totalCycles: 809,
      lengthCount: 71,
      poolLength: 25,
      poolLengthUnit: 'metres',
    } as const

    it('gives the SWOLF the room of the maximum heart rate, so there are still six', () => {
      const tiles = buildActivityMetrics(makeActivity(swim), 'metric', visible)

      expect(tiles.map((tile) => tile.key)).toEqual([
        'distance',
        'time',
        'pace',
        'swolf',
        'avgHr',
        'calories',
      ])
      expect(tiles[3]).toMatchObject({
        value: '39',
        unit: null,
        hintLength: { value: '25', unit: 'm' },
      })
    })

    it('names a pool in yards in yards, whatever units the viewer uses', () => {
      const activity = makeActivity({ ...swim, poolLength: 22.86, poolLengthUnit: 'yards' })

      const swolf = buildActivityMetrics(activity, 'metric', visible).find(
        (tile) => tile.key === 'swolf',
      )

      expect(swolf?.hintLength).toEqual({ value: '25', unit: 'yd' })
    })

    it('has no note without a pool length', () => {
      const activity = makeActivity({ ...swim, poolLength: null, poolLengthUnit: null })

      const swolf = buildActivityMetrics(activity, 'metric', visible).find(
        (tile) => tile.key === 'swolf',
      )

      expect(swolf?.value).toBe('39')
      expect(swolf?.hintKey).toBeUndefined()
    })

    it.each(['cadence', 'pace', 'speed'] as const)(
      'leaves the SWOLF out when the %s is hidden, as it would give it away',
      (field) => {
        const tiles = buildActivityMetrics(makeActivity(swim), 'metric', {
          ...visible,
          [field]: false,
        })

        expect(tiles.map((tile) => tile.key)).not.toContain('swolf')
      },
    )

    it.each(['totalTimerTime', 'totalCycles', 'lengthCount'] as const)(
      'has no SWOLF without its %s, and shows the maximum heart rate again',
      (field) => {
        const tiles = buildActivityMetrics(
          makeActivity({ ...swim, [field]: null }),
          'metric',
          visible,
        )

        expect(tiles.map((tile) => tile.key)).toEqual([
          'distance',
          'time',
          'pace',
          'avgHr',
          'maxHr',
          'calories',
        ])
      },
    )
  })

  it.each([
    ['walk', 'pace'],
    ['hike', 'pace'],
    ['nordic_ski', 'avgSpeed'],
    ['alpine_ski', 'avgSpeed'],
    ['inline_skating', 'avgSpeed'],
    ['ice_skate', 'avgSpeed'],
  ] as const)('shows elevation and heart rate for %s, with %s', (activityType, tempo) => {
    const keys = buildActivityMetrics(
      makeActivity({ activityType, averageSpeed: 3 }),
      'metric',
      visible,
    ).map((tile) => tile.key)
    expect(keys).toEqual(['distance', 'time', tempo, 'elevationGain', 'avgHr', 'calories'])
  })

  it.each([
    ['lap_swimming', 'pace'],
    ['open_water_swimming', 'pace'],
    ['rowing', 'pace'],
    ['kayaking', 'pace'],
    ['stand_up_paddling', 'pace'],
    ['surf', 'avgSpeed'],
    ['sailing', 'avgSpeed'],
  ] as const)('leaves elevation out for %s, with %s', (activityType, tempo) => {
    const keys = buildActivityMetrics(
      makeActivity({ activityType, elevationGain: 12, averageSpeed: 3 }),
      'metric',
      visible,
    ).map((tile) => tile.key)
    expect(keys).toEqual(['distance', 'time', tempo, 'avgHr', 'maxHr', 'calories'])
  })

  it('hides elevation and heart rate from a viewer who may not see them', () => {
    const keys = (['run', 'ride', 'walk'] as const).flatMap((activityType) =>
      buildActivityMetrics(makeActivity({ activityType }), 'metric', {
        ...visible,
        hr: false,
        elevation: false,
      }).map((tile) => tile.key),
    )
    expect(keys).not.toContain('avgHr')
    expect(keys).not.toContain('maxHr')
    expect(keys).not.toContain('elevationGain')
  })

  it('leaves out heart rate and elevation the activity does not have', () => {
    const keys = buildActivityMetrics(
      makeActivity({ activityType: 'walk', averageHr: null, maxHr: null, elevationGain: null }),
      'metric',
      visible,
    ).map((tile) => tile.key)
    expect(keys).toEqual(['distance', 'time', 'pace', 'calories'])
  })

  it('shows only calories/time/HR for non-distance activities (e.g. strength)', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'strength_training', totalElapsedTime: 3500 }),
      'metric',
      visible,
    )
    const keys = tiles.map((tile) => tile.key)
    expect(keys).toEqual(['calories', 'time', 'avgHr'])
    expect(keys).not.toContain('distance')
  })

  it('leads with a jumps tile for jump rope when total cycles are present', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'jump_rope', totalCycles: 1200 }),
      'metric',
      visible,
    )
    const jumps = tiles.find((tile) => tile.key === 'jumps')
    expect(tiles[0]?.key).toBe('jumps')
    expect(jumps?.value).toBe('1,200')
    expect(jumps?.labelKey).toBe('activities.metrics.jumps')
  })

  it('omits the jumps tile for jump rope without total cycles', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'jump_rope', totalCycles: null }),
      'metric',
      visible,
    )
    expect(tiles.map((tile) => tile.key)).not.toContain('jumps')
  })

  it('does not show a jumps tile for other non-distance activities', () => {
    const tiles = buildActivityMetrics(
      makeActivity({ activityType: 'strength_training', totalCycles: 500 }),
      'metric',
      visible,
    )
    expect(tiles.map((tile) => tile.key)).not.toContain('jumps')
  })

  it('hides heart-rate tiles for a privacy-restricted swimmer but keeps pace', () => {
    const tiles = buildActivityMetrics(makeActivity({ activityType: 'lap_swimming' }), 'metric', {
      ...visible,
      hr: false,
    })
    const keys = tiles.map((tile) => tile.key)
    expect(keys).not.toContain('avgHr')
    expect(keys).not.toContain('maxHr')
    expect(keys).toContain('pace')
  })
})

describe('formatLapTempo', () => {
  it('uses pace for running and speed for cycling', () => {
    expect(formatLapTempo(0.3, null, 'run', 'metric')).toEqual({ value: '5:00', unit: 'minPerKm' })
    expect(formatLapTempo(null, 10, 'ride', 'metric')).toEqual({ value: '36.00', unit: 'kmh' })
    expect(formatLapTempo(null, null, 'run', 'metric')).toBeNull()
  })
})
