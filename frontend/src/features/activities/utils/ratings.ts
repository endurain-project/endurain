/** One level of the perceived-exertion scale (Borg CR10, session RPE). */
export interface RpeLevel {
  /** 1 to 10, the number athletes know the scale by. */
  level: number
  /** What the server stores: ten times the level. */
  value: number
  /** Message key of the word for the level; neighbouring levels can share one. */
  labelKey: string
}

/** One level of the feeling scale. */
export interface FeelingLevel {
  /** What the server stores. */
  value: number
  /** Message key of the word for the level. */
  labelKey: string
}

const RPE_WORDS = [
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
] as const

const FEELING_WORDS = ['veryWeak', 'weak', 'normal', 'strong', 'veryStrong'] as const

/** The perceived-exertion levels, easiest first. */
export const RPE_LEVELS: readonly RpeLevel[] = RPE_WORDS.map((word, index) => ({
  level: index + 1,
  value: (index + 1) * 10,
  labelKey: `activities.ratings.rpeLevels.${word}`,
}))

/** The feeling levels, weakest first. */
export const FEELING_LEVELS: readonly FeelingLevel[] = FEELING_WORDS.map((word, index) => ({
  value: index * 25,
  labelKey: `activities.ratings.feelingLevels.${word}`,
}))

/**
 * Reads a stored perceived exertion as the nearest level, a half rounding up. A recording can hold
 * a value between levels.
 *
 * @param stored - The stored value.
 * @returns The stored value of the nearest level (10 to 100).
 */
export function nearestRpe(stored: number): number {
  return Math.min(10, Math.max(1, Math.round(stored / 10))) * 10
}

/**
 * Reads a stored feeling as the nearest level.
 *
 * @param stored - The stored value.
 * @returns The stored value of the nearest level (0 to 100).
 */
export function nearestFeeling(stored: number): number {
  return Math.min(4, Math.max(0, Math.round(stored / 25))) * 25
}

/**
 * Finds the perceived-exertion level a stored value reads as.
 *
 * @param stored - The stored value.
 * @returns The level.
 */
export function rpeLevelOf(stored: number): RpeLevel {
  return RPE_LEVELS[nearestRpe(stored) / 10 - 1]!
}

/**
 * Finds the feeling level a stored value reads as.
 *
 * @param stored - The stored value.
 * @returns The level.
 */
export function feelingLevelOf(stored: number): FeelingLevel {
  return FEELING_LEVELS[nearestFeeling(stored) / 25]!
}
