import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import { describe, expect, it } from 'vitest'

import { DAY_METRICS, type DayMetricId } from '@/features/calendar/dayMetrics'

/**
 * Every API read that covers a range of dates is either on the calendar or left out for a stated reason, as
 * `docs/developer-guide/calendar.md` asks. A new one fails here until somebody decides.
 */

/** The reads the calendar shows, and the day metrics each one feeds; the activities and their loads are not metrics. */
const ON_THE_CALENDAR: Record<string, readonly DayMetricId[]> = {
  '/activities': [],
  '/health/fasting': ['fasting'],
  '/health/poop/chart': ['poop'],
  '/health/sleep/chart': ['sleep'],
  '/health/sleep/chart/overnight-hrv': ['hrv'],
  '/health/sleep/chart/resting-heart-rate': ['rhr'],
  '/health/steps/chart': ['steps'],
  '/health/water/chart': ['water'],
  '/health/weight/chart': ['weight'],
  '/training/load': ['load', 'fitness', 'fatigue', 'form'],
  '/training/load/activities': [],
}

const SAME_DATA = 'the records behind a chart read that is on the calendar'

/** The reads the calendar leaves out, and why. */
const LEFT_OUT: Record<string, string> = {
  '/activities/heatmap': 'places on a map, not values of a day',
  '/health/poop': SAME_DATA,
  '/health/sleep': SAME_DATA,
  '/health/sleep/days': SAME_DATA,
  '/health/steps': SAME_DATA,
  '/health/steps/days': SAME_DATA,
  '/health/water': SAME_DATA,
  '/health/water/days': SAME_DATA,
  '/health/weight': SAME_DATA,
  '/health/weight/days': SAME_DATA,
  '/users/{user_id}/activities': 'the activities of other people; the calendar is your own',
}

/** The paths of the API whose `GET` takes a `start_date`, without the version prefix. */
function datedReads(): string[] {
  const source = readFileSync(join(process.cwd(), 'src/types/api.generated.ts'), 'utf8')
  const reads: string[] = []
  for (const [, path, body] of source.matchAll(/\n {4}"(\/[^"]+)": \{(.*?)\n {4}\};/gs)) {
    const operation = /\n {8}get: operations\["(\w+)"\]/.exec(body!)?.[1]
    if (!operation) continue
    const start = source.indexOf(`\n    ${operation}: {`)
    const parameters = source.slice(start, source.indexOf('requestBody', start))
    if (/\bstart_date\?*:/.test(parameters)) {
      reads.push(path!.replace(/^\/api\/v\d+/, ''))
    }
  }
  return reads.sort()
}

describe('calendar coverage', () => {
  it('decides about every API read that covers a range of dates', () => {
    const decided = [...Object.keys(ON_THE_CALENDAR), ...Object.keys(LEFT_OUT)].sort()

    expect(
      decided,
      'Add the read to ON_THE_CALENDAR or, with a reason, to LEFT_OUT: docs/developer-guide/calendar.md',
    ).toEqual(datedReads())
  })

  it('names every day metric under the read that feeds it', () => {
    expect(Object.values(ON_THE_CALENDAR).flat().sort()).toEqual(
      DAY_METRICS.map((metric) => metric.id).sort(),
    )
  })
})
