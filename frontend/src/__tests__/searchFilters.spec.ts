import { describe, expect, it } from 'vitest'

import { ACTIVITY_CATEGORY_FILTERS } from '@/features/activities/utils/activityCategories'
import {
  ALL_ACTIVITY_CATEGORIES,
  ALL_GEAR_TYPES,
  activityTypesInCategory,
  filterGearsByType,
} from '@/features/search/utils/filters'

describe('activityTypesInCategory', () => {
  it('sends no type for the "all" sentinel or an unknown category', () => {
    expect(activityTypesInCategory(ALL_ACTIVITY_CATEGORIES)).toEqual([])
    expect(activityTypesInCategory('does-not-exist')).toEqual([])
  })

  it('lists every type of a single-family discipline', () => {
    expect(activityTypesInCategory('running')).toEqual([
      'run',
      'trail_run',
      'virtual_run',
      'track_run',
      'treadmill_run',
    ])
    expect(activityTypesInCategory('swimming')).toEqual(['lap_swimming', 'open_water_swimming'])
    expect(activityTypesInCategory('rowing')).toEqual(['rowing', 'kayaking'])
  })

  it('groups skiing, snowshoeing, snowboarding, and ice skating under winter sports', () => {
    expect(activityTypesInCategory('winterSports')).toEqual([
      'alpine_ski',
      'nordic_ski',
      'snowboard',
      'ice_skate',
      'snow_shoeing',
    ])
  })

  it('groups windsurf, sailing, paddling, surf, and kitesurf under water sports', () => {
    expect(activityTypesInCategory('waterSports')).toEqual([
      'windsurf',
      'stand_up_paddling',
      'surf',
      'sailing',
      'kitesurf',
    ])
  })

  it('groups climbing with mountaineering, which is also a walking type', () => {
    expect(activityTypesInCategory('climbing')).toEqual([
      'rock_climbing',
      'indoor_climbing',
      'bouldering',
      'mountaineering',
    ])
    expect(activityTypesInCategory('walking')).toContain('mountaineering')
  })

  it('keeps inline skating separate from ice skating', () => {
    expect(activityTypesInCategory('skating')).toEqual(['inline_skating'])
  })

  it('groups the gym and fitness types under fitness', () => {
    expect(activityTypesInCategory('fitness')).toEqual([
      'workout',
      'yoga',
      'strength_training',
      'crossfit',
      'cardio_training',
      'hiit',
      'jump_rope',
    ])
  })

  it('keeps only the multisport type under multisport', () => {
    expect(activityTypesInCategory('multisport')).toEqual(['multisport'])
  })

  it('exposes a stable, duplicate-free set of category values', () => {
    const values = ACTIVITY_CATEGORY_FILTERS.map((filter) => filter.value)

    expect(new Set(values).size).toBe(values.length)
    expect(values.every((value) => value.length > 0)).toBe(true)
  })
})

describe('filterGearsByType', () => {
  const gears = [
    { gearType: 'bike' as const },
    { gearType: 'shoes' as const },
    { gearType: 'shoes' as const },
    { gearType: 'ski' as const },
  ]

  it('returns a copy of every gear for the "all" sentinel', () => {
    const result = filterGearsByType(gears, ALL_GEAR_TYPES)

    expect(result).toHaveLength(gears.length)
    expect(result).not.toBe(gears)
  })

  it('keeps only gears of the requested type', () => {
    expect(filterGearsByType(gears, 'shoes')).toEqual([
      { gearType: 'shoes' },
      { gearType: 'shoes' },
    ])
    expect(filterGearsByType(gears, 'ski')).toEqual([{ gearType: 'ski' }])
  })

  it('returns nothing for a type with no matches', () => {
    expect(filterGearsByType(gears, 'wetsuit')).toEqual([])
  })
})
