import { describe, expect, it } from 'vitest'
import { Bike, Footprints, Mountain, Route, Sailboat, Waves, Wind } from '@lucide/vue'

import { activityBadgeClasses } from '@/components/ui/activity-type-badge'

import {
  activityBadgeCategory,
  activityTypeIsClimbing,
  activityTypeIsCycling,
  activityTypeIsRunning,
  activityTypeIsSwimming,
  activityTypeIsVirtual,
  activityTypeGearTypes,
  activityTypeUsesKnots,
  activityTypeUsesPace,
  lapCyclesLabelKey,
  presentActivityType,
  sortActivityTypesByLabel,
} from '@/features/activities/utils/activityType'
import type { ActivityType } from '@/features/activities/types'
import { GEAR_TYPE } from '@/features/gears/utils/gearType'

/** A type a newer backend may send that this client does not know yet. */
const UNKNOWN = 'curling' as ActivityType

describe('activityTypeGearTypes', () => {
  it('maps each activity family to its gear type', () => {
    expect(activityTypeGearTypes('ride')).toEqual([GEAR_TYPE.BICYCLE])
    expect(activityTypeGearTypes('run')).toEqual([GEAR_TYPE.SHOES])
    expect(activityTypeGearTypes('walk')).toEqual([GEAR_TYPE.SHOES])
    expect(activityTypeGearTypes('lap_swimming')).toEqual([GEAR_TYPE.WETSUIT])
    expect(activityTypeGearTypes('tennis')).toEqual([GEAR_TYPE.RACQUET])
    expect(activityTypeGearTypes('alpine_ski')).toEqual([GEAR_TYPE.SKIS])
    expect(activityTypeGearTypes('snowboard')).toEqual([GEAR_TYPE.SNOWBOARD])
    expect(activityTypeGearTypes('windsurf')).toEqual([GEAR_TYPE.WINDSURF])
    expect(activityTypeGearTypes('stand_up_paddling')).toEqual([GEAR_TYPE.WATER_SPORTS_BOARD])
    expect(activityTypeGearTypes('surf')).toEqual([GEAR_TYPE.WATER_SPORTS_BOARD])
    expect(activityTypeGearTypes('kitesurf')).toEqual([GEAR_TYPE.WATER_SPORTS_BOARD])
  })

  it('pairs shoes with a treadmill indoors on foot and a bike with a trainer indoors on a bike', () => {
    for (const type of ['treadmill_run', 'virtual_run', 'indoor_walk'] as const) {
      expect(activityTypeGearTypes(type)).toEqual([GEAR_TYPE.SHOES, GEAR_TYPE.TREADMILL])
    }
    for (const type of ['indoor_ride', 'virtual_ride'] as const) {
      expect(activityTypeGearTypes(type)).toEqual([GEAR_TYPE.BICYCLE, GEAR_TYPE.BIKE_TRAINER])
    }
  })

  it('gives snowshoeing shoes', () => {
    expect(activityTypeGearTypes('snow_shoeing')).toEqual([GEAR_TYPE.SHOES])
  })

  it('gives mountaineering shoes, and climbing none', () => {
    expect(activityTypeGearTypes('mountaineering')).toEqual([GEAR_TYPE.SHOES])
    expect(activityTypeGearTypes('bouldering')).toEqual([])
  })

  it('returns no gear type for activity families with no associated gear', () => {
    expect(activityTypeGearTypes('strength_training')).toEqual([])
    expect(activityTypeGearTypes('hiit')).toEqual([])
    expect(activityTypeGearTypes(UNKNOWN)).toEqual([])
  })
})

describe('activity type predicates', () => {
  it('classifies running, cycling and swimming types', () => {
    expect(activityTypeIsRunning('run')).toBe(true)
    expect(activityTypeIsRunning('ride')).toBe(false)
    expect(activityTypeIsCycling('ride')).toBe(true)
    expect(activityTypeIsSwimming('lap_swimming')).toBe(true)
    expect(activityTypeIsSwimming('open_water_swimming')).toBe(true)
  })

  it('classifies the climbing types, which mountaineering is not one of', () => {
    for (const type of ['rock_climbing', 'indoor_climbing', 'bouldering'] as const) {
      expect(activityTypeIsClimbing(type)).toBe(true)
    }
    expect(activityTypeIsClimbing('mountaineering')).toBe(false)
  })

  it('flags virtual run/ride types', () => {
    expect(activityTypeIsVirtual('virtual_run')).toBe(true)
    expect(activityTypeIsVirtual('virtual_ride')).toBe(true)
    expect(activityTypeIsVirtual('run')).toBe(false)
  })

  it('uses pace for foot/water sports and speed for cycling', () => {
    expect(activityTypeUsesPace('run')).toBe(true)
    expect(activityTypeUsesPace('lap_swimming')).toBe(true)
    expect(activityTypeUsesPace('rowing')).toBe(true)
    expect(activityTypeUsesPace('ride')).toBe(false)
    expect(activityTypeUsesPace('kitesurf')).toBe(false)
  })

  it('uses knots for marine sports', () => {
    expect(activityTypeUsesKnots('sailing')).toBe(true)
    expect(activityTypeUsesKnots('windsurf')).toBe(true)
    expect(activityTypeUsesKnots('kitesurf')).toBe(true)
    expect(activityTypeUsesKnots('ride')).toBe(false)
  })
})

describe('lapCyclesLabelKey', () => {
  it('labels the cycle column per sport', () => {
    expect(lapCyclesLabelKey('rowing')).toBe('activities.laps.strokes') // rowing
    expect(lapCyclesLabelKey('kayaking')).toBe('activities.laps.strokes') // kayaking
    expect(lapCyclesLabelKey('stand_up_paddling')).toBe('activities.laps.strokes') // SUP
    expect(lapCyclesLabelKey('lap_swimming')).toBe('activities.laps.strokes') // swimming
    expect(lapCyclesLabelKey('ride')).toBe('activities.laps.revolutions') // cycling
    expect(lapCyclesLabelKey('run')).toBe('activities.laps.strides') // running
    expect(lapCyclesLabelKey('walk')).toBe('activities.laps.strides') // walking
    expect(lapCyclesLabelKey('jump_rope')).toBe('activities.laps.jumps') // jump rope
  })

  it('falls back to the generic cycles label', () => {
    expect(lapCyclesLabelKey('workout')).toBe('activities.laps.cycles') // workout
    expect(lapCyclesLabelKey(UNKNOWN)).toBe('activities.laps.cycles')
  })
})

describe('activityBadgeCategory', () => {
  it('maps each discipline to a badge colour category', () => {
    expect(activityBadgeCategory('run')).toBe('running')
    expect(activityBadgeCategory('ride')).toBe('cycling')
    expect(activityBadgeCategory('lap_swimming')).toBe('swimming')
    expect(activityBadgeCategory('walk')).toBe('hiking')
    expect(activityBadgeCategory('tennis')).toBe('other')
  })

  it('gives multisport its own category instead of the fallback', () => {
    expect(activityBadgeCategory('multisport')).toBe('multisport')
    expect(activityBadgeClasses.multisport).toBe(
      'bg-activity-multisport-bg text-activity-multisport-text',
    )
    expect(activityBadgeClasses.multisport).not.toBe(activityBadgeClasses.other)
  })
})

describe('presentActivityType', () => {
  it('bundles label key, badge and icon for known types', () => {
    expect(presentActivityType('run')).toEqual({
      labelKey: 'activities.types.run',
      badge: 'running',
      icon: Footprints,
    })
    expect(presentActivityType('ride').icon).toBe(Bike)
    expect(presentActivityType('lap_swimming').icon).toBe(Waves)
    expect(presentActivityType('sailing').icon).toBe(Sailboat)
  })

  it('gives kitesurfing the wind icon, as windsurfing', () => {
    expect(presentActivityType('kitesurf')).toMatchObject({
      labelKey: 'activities.types.kitesurf',
      icon: Wind,
    })
  })

  it('gives climbing and mountaineering a mountain', () => {
    expect(presentActivityType('bouldering')).toMatchObject({
      labelKey: 'activities.types.bouldering',
      icon: Mountain,
    })
    expect(presentActivityType('mountaineering')).toMatchObject({
      labelKey: 'activities.types.mountaineering',
      icon: Mountain,
    })
  })

  it('gives multisport a dedicated icon, badge and label', () => {
    expect(presentActivityType('multisport')).toEqual({
      labelKey: 'activities.types.multisport',
      badge: 'multisport',
      icon: Route,
    })
    expect(presentActivityType('multisport').icon).not.toBe(presentActivityType('workout').icon)
  })

  it('falls back to a generic workout label for unknown types', () => {
    expect(presentActivityType(UNKNOWN).labelKey).toBe('activities.types.workout')
  })
})

describe('sortActivityTypesByLabel', () => {
  const labels: Record<string, string> = {
    [presentActivityType('run').labelKey]: 'Zebra',
    [presentActivityType('ride').labelKey]: 'Ärger',
    [presentActivityType('lap_swimming').labelKey]: 'Apfel',
  }
  const t = (key: string) => labels[key]!

  it('orders by translated label, not by key', () => {
    expect(sortActivityTypesByLabel(['run', 'ride', 'lap_swimming'], t, 'en')).toEqual([
      'lap_swimming',
      'ride',
      'run',
    ])
  })

  it('follows the locale collation rules', () => {
    // German sorts Ä with A; Swedish sorts Ä after Z.
    expect(sortActivityTypesByLabel(['run', 'ride', 'lap_swimming'], t, 'de')).toEqual([
      'lap_swimming',
      'ride',
      'run',
    ])
    expect(sortActivityTypesByLabel(['run', 'ride', 'lap_swimming'], t, 'sv')).toEqual([
      'lap_swimming',
      'run',
      'ride',
    ])
  })
})
