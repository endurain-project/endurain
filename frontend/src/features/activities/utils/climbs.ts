/**
 * Pure helpers for the climbs of a climbing activity: what came of each climb,
 * and the figures the climbs table opens with.
 */

import type { ActivityClimb, ClimbGradeScale } from '@/features/activities/types'

/** What came of a climb, also the i18n leaf under `activities.climbs.results`. */
export type ClimbResult = 'sent' | 'completed' | 'attempted'

/**
 * Resolves what came of a climb. A climb marked as sent is also completed, so
 * the stronger of the two is named.
 *
 * @param climb - The climb.
 * @returns The result, or `null` when the device recorded none.
 */
export function climbResult(climb: ActivityClimb): ClimbResult | null {
  if (climb.sent) {
    return 'sent'
  }
  if (climb.completed) {
    return 'completed'
  }
  return climb.sent === null && climb.completed === null ? null : 'attempted'
}

/** A grade and the scale it is on. */
export interface ClimbGrade {
  scale: ClimbGradeScale
  grade: string
}

/** The figures of a list of climbs. */
export interface ClimbsSummary {
  /** How many climbs there are. */
  total: number
  /** How many were completed; `null` when no climb has a recorded result. */
  completed: number | null
  /** The hardest completed grade of each scale, in the order the scales first appear. */
  hardest: ClimbGrade[]
}

/**
 * Summarises climbs. Grades are compared within their own scale only, as a rank
 * says nothing across scales.
 *
 * @param climbs - The climbs, in start order.
 * @returns The summary.
 */
export function summarizeClimbs(climbs: readonly ActivityClimb[]): ClimbsSummary {
  const results = climbs.map(climbResult)
  const done = climbs.filter((_, index) => {
    const result = results[index]
    return result === 'sent' || result === 'completed'
  })
  const hardest = new Map<ClimbGradeScale, ClimbGrade & { rank: number }>()
  for (const { gradeScale: scale, grade, gradeRank: rank } of done) {
    if (scale === null || grade === null || rank === null) {
      continue
    }
    const best = hardest.get(scale)
    if (!best || rank > best.rank) {
      hardest.set(scale, { scale, grade, rank })
    }
  }
  return {
    total: climbs.length,
    completed: results.some((result) => result !== null) ? done.length : null,
    hardest: [...hardest.values()].map(({ scale, grade }) => ({ scale, grade })),
  }
}
