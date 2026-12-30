import { describe, expect, it } from 'vitest'

import {
  FEELING_LEVELS,
  nearestFeeling,
  nearestRpe,
  RPE_LEVELS,
} from '@/features/activities/utils/ratings'

describe('RPE_LEVELS', () => {
  it('has the ten Borg CR10 levels, stored as ten times the level', () => {
    expect(RPE_LEVELS.map((level) => level.value)).toEqual([
      10, 20, 30, 40, 50, 60, 70, 80, 90, 100,
    ])
    expect(RPE_LEVELS.map((level) => level.level)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
  })

  it('names the levels, some of which share a word', () => {
    const words = RPE_LEVELS.map((level) => level.labelKey.split('.').pop())
    expect(words).toEqual([
      'veryEasy',
      'easy',
      'moderate',
      'somewhatHard',
      'hard',
      'hard',
      'veryHard',
      'veryHard',
      'veryHard',
      'maximal',
    ])
  })
})

describe('FEELING_LEVELS', () => {
  it('has five levels from 0 to 100', () => {
    expect(FEELING_LEVELS.map((level) => level.value)).toEqual([0, 25, 50, 75, 100])
    expect(FEELING_LEVELS.map((level) => level.labelKey.split('.').pop())).toEqual([
      'veryWeak',
      'weak',
      'normal',
      'strong',
      'veryStrong',
    ])
  })
})

describe('nearestRpe', () => {
  it.each([
    [10, 10],
    [70, 70],
    [100, 100],
    [34, 30],
    [35, 40],
    [36, 40],
    [95, 100],
    [94, 90],
  ])('reads %i as the level stored as %i', (stored, level) => {
    expect(nearestRpe(stored)).toBe(level)
  })

  it('keeps a value below or above the scale on its ends', () => {
    expect(nearestRpe(0)).toBe(10)
    expect(nearestRpe(4)).toBe(10)
    expect(nearestRpe(120)).toBe(100)
  })
})

describe('nearestFeeling', () => {
  it.each([
    [0, 0],
    [25, 25],
    [100, 100],
    [12, 0],
    [13, 25],
    [60, 50],
    [63, 75],
    [88, 100],
  ])('reads %i as the level stored as %i', (stored, level) => {
    expect(nearestFeeling(stored)).toBe(level)
  })

  it('keeps a value out of the scale on its ends', () => {
    expect(nearestFeeling(-5)).toBe(0)
    expect(nearestFeeling(130)).toBe(100)
  })
})
