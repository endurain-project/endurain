import { describe, expect, it } from 'vitest'

import {
  activityDay,
  calendarWeeks,
  groupByDay,
  loadWindow,
  weekValue,
} from '@/features/calendar/utils/calendarDays'
import { activityUuid, makeActivity } from '@/__tests__/fixtures/activity'

describe('calendarWeeks', () => {
  it('covers the month in whole weeks from the first weekday of the user', () => {
    const monday = calendarWeeks('2026-12', 'monday')
    const sunday = calendarWeeks('2026-12', 'sunday')

    expect(monday).toHaveLength(5)
    expect(monday[0]![0]).toBe('2026-11-30')
    expect(monday[4]![6]).toBe('2027-01-03')
    expect(sunday[0]![0]).toBe('2026-11-29')
    expect(sunday[4]![6]).toBe('2027-01-02')
  })

  it('takes four weeks when the month fits them, and six when it needs them', () => {
    expect(calendarWeeks('2027-02', 'monday')).toHaveLength(4)
    expect(calendarWeeks('2026-08', 'monday')).toHaveLength(6)
  })
})

describe('activityDay', () => {
  it('is the day in the timezone the activity was recorded in', () => {
    const startTime = '2026-12-10T22:30:00Z'

    expect(activityDay(makeActivity({ startTime, timezone: 'Asia/Tokyo' }))).toBe('2026-12-11')
    expect(activityDay(makeActivity({ startTime, timezone: 'America/New_York' }))).toBe(
      '2026-12-10',
    )
  })

  it('reads an activity without a timezone in UTC, as the server filters it', () => {
    expect(activityDay(makeActivity({ startTime: '2026-12-10T23:59:00Z', timezone: null }))).toBe(
      '2026-12-10',
    )
  })

  it('is unknown without a start time', () => {
    expect(activityDay(makeActivity({ startTime: null }))).toBeNull()
  })
})

describe('groupByDay', () => {
  it('keeps the activities of a day together in the order given', () => {
    const at = (n: number, startTime: string) =>
      makeActivity({ id: activityUuid(n), startTime, timezone: 'UTC' })
    const days = groupByDay([
      at(1, '2026-12-01T07:00:00Z'),
      at(2, '2026-12-01T18:00:00Z'),
      at(3, '2026-12-02T07:00:00Z'),
      makeActivity({ id: activityUuid(4), startTime: null }),
    ])

    expect(days.get('2026-12-01')?.map((activity) => activity.id)).toEqual([
      activityUuid(1),
      activityUuid(2),
    ])
    expect(days.get('2026-12-02')).toHaveLength(1)
    expect(days.size).toBe(2)
  })
})

describe('weekValue', () => {
  const week = ['2026-12-07', '2026-12-08', '2026-12-09']
  const values = new Map([
    ['2026-12-07', 10],
    ['2026-12-09', 20],
    ['2026-12-10', 1000],
  ])

  it('adds up, averages the days that have a value, or takes the last one', () => {
    expect(weekValue(values, week, 'sum')).toBe(30)
    expect(weekValue(values, week, 'average')).toBe(15)
    expect(weekValue(values, week, 'last')).toBe(20)
  })

  it('has no value for a week without any', () => {
    expect(weekValue(new Map(), week, 'sum')).toBeNull()
  })
})

describe('loadWindow', () => {
  const today = '2026-06-01'

  it('names the end of a range that is over', () => {
    const range = { startDate: '2026-03-30', endDate: '2026-05-03' }

    expect(loadWindow(range, today)).toEqual(range)
  })

  it('never starts or ends on a day that may not have begun where the user lives', () => {
    const range = { startDate: '2026-06-01', endDate: '2026-07-05' }

    expect(loadWindow(range, today)).toEqual({ startDate: '2026-05-31' })
    expect(loadWindow({ startDate: '2026-04-27', endDate: '2026-05-31' }, today)).toEqual({
      startDate: '2026-04-27',
    })
  })
})
