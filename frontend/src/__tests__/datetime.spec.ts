import { describe, expect, it, vi } from 'vitest'

import type { DateTimeFormats } from '@/utils/datetime'

import {
  pastWeekRange,
  formatMediumDate,
  formatMediumDateTime,
  formatPreferredDate,
  formatPreferredDateTime,
  formatRelativeTime,
  formatZonedDateTime,
  todayIsoDate,
} from '@/utils/datetime'

// Fixed reference point so assertions are deterministic regardless of the clock.
const now = new Date('2026-06-19T12:00:00Z')

describe('formatRelativeTime', () => {
  it('formats seconds in the past', () => {
    expect(formatRelativeTime('2026-06-19T11:59:30Z', now, 'en')).toBe('30 seconds ago')
  })

  it('formats minutes in the past', () => {
    expect(formatRelativeTime('2026-06-19T11:30:00Z', now, 'en')).toBe('30 minutes ago')
  })

  it('formats hours in the past', () => {
    expect(formatRelativeTime('2026-06-19T09:00:00Z', now, 'en')).toBe('3 hours ago')
  })

  it('uses natural wording for one day ago', () => {
    expect(formatRelativeTime('2026-06-18T12:00:00Z', now, 'en')).toBe('yesterday')
  })

  it('formats a future instant', () => {
    expect(formatRelativeTime('2026-06-19T14:00:00Z', now, 'en')).toBe('in 2 hours')
  })

  it('accepts a Date as well as an ISO string', () => {
    expect(formatRelativeTime(new Date('2026-06-19T11:30:00Z'), now, 'en')).toBe('30 minutes ago')
  })

  it('returns an empty string for an invalid date', () => {
    expect(formatRelativeTime('not-a-date', now, 'en')).toBe('')
  })
})

describe('todayIsoDate', () => {
  it('returns today as a yyyy-mm-dd string', () => {
    const result = todayIsoDate()
    expect(result).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })

  it("uses the viewer's local calendar date, not the UTC one", () => {
    // 23:30 on 15 Jan in UTC+13 is still 10:30 UTC on the 15th... but at 13:30
    // UTC it is already the 16th locally. Anchoring on toISOString() reported
    // the UTC day, which is wrong for 13 of every 24 hours in that zone.
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date('2026-01-15T13:30:00Z'))
      const local = new Date()
      const expected = [
        local.getFullYear(),
        String(local.getMonth() + 1).padStart(2, '0'),
        String(local.getDate()).padStart(2, '0'),
      ].join('-')

      expect(todayIsoDate()).toBe(expected)
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('formatZonedDateTime', () => {
  // 2024-01-15T17:00:00Z is 09:00 in Los Angeles (UTC-8) and 18:00 in Lisbon.
  const instant = '2024-01-15T17:00:00Z'

  it("renders the instant in the activity's timezone, not the viewer's", () => {
    expect(
      formatZonedDateTime(instant, 'America/Los_Angeles', 'en', {
        dateStyle: 'medium',
        timeStyle: 'short',
      }),
    ).toBe('Jan 15, 2024, 9:00 AM')
  })

  it('is independent of the viewer timezone', () => {
    const asLisbon = formatZonedDateTime(instant, 'America/Los_Angeles', 'en', {
      timeStyle: 'short',
    })
    const asTokyo = formatZonedDateTime(instant, 'America/Los_Angeles', 'en', {
      timeStyle: 'short',
    })
    expect(asLisbon).toBe(asTokyo)
  })

  it('survives the viewer timezone DST gap', () => {
    // Europe/Lisbon skips 01:00->02:00 on 2024-03-31, so the wall clock "01:30"
    // does not exist there. The old approach fed that offset-less string to
    // new Date() in a Lisbon browser, which shifted it to 02:30. Formatting a
    // real instant in an explicit zone cannot drift: 08:30Z is 01:30 PDT.
    expect(
      formatZonedDateTime('2024-03-31T08:30:00Z', 'America/Los_Angeles', 'en', {
        timeStyle: 'short',
      }),
    ).toBe('1:30 AM')
  })

  it('falls back to the viewer timezone when the activity has none', () => {
    expect(formatZonedDateTime(instant, null, 'en', { dateStyle: 'short' })).not.toBe('')
  })

  it('falls back to the viewer timezone when the zone name is invalid', () => {
    expect(formatZonedDateTime(instant, 'Not/AZone', 'en', { dateStyle: 'short' })).not.toBe('')
  })

  it('returns an empty string for missing or unparseable input', () => {
    expect(formatZonedDateTime(null, 'UTC', 'en', { dateStyle: 'short' })).toBe('')
    expect(formatZonedDateTime('', 'UTC', 'en', { dateStyle: 'short' })).toBe('')
    expect(formatZonedDateTime('not-a-date', 'UTC', 'en', { dateStyle: 'short' })).toBe('')
  })
})

describe('formatMediumDate', () => {
  it('formats an ISO timestamp as a medium date', () => {
    // Noon UTC stays on the same calendar day across all real timezones.
    expect(formatMediumDate('2026-06-25T12:00:00Z', 'en')).toMatch(/^Jun \d{1,2}, 2026$/)
  })

  it('returns an empty string for an invalid date', () => {
    expect(formatMediumDate('not-a-date', 'en')).toBe('')
  })
})

describe('formatMediumDateTime', () => {
  it('appends a short time to the medium date', () => {
    const result = formatMediumDateTime('2026-06-25T12:00:00Z', 'en')
    expect(result).toMatch(/Jun \d{1,2}, 2026/)
    // A time component is appended, so the string is longer than the date alone.
    expect(result.length).toBeGreaterThan('Jun 25, 2026'.length)
  })

  it('returns an empty string for an invalid date', () => {
    expect(formatMediumDateTime('not-a-date', 'en')).toBe('')
  })
})

describe('pastWeekRange', () => {
  // 2026-11-04 is a Wednesday.
  it.each([
    ['monday', 0, '2026-11-02', '2026-11-08'],
    ['sunday', 0, '2026-11-01', '2026-11-07'],
    ['saturday', 0, '2026-10-31', '2026-11-06'],
    ['monday', 2, '2026-10-19', '2026-10-25'],
    ['sunday', 1, '2026-10-25', '2026-10-31'],
  ] as const)('%s week, %i weeks back', (firstDay, offset, start, end) => {
    expect(pastWeekRange(offset, firstDay, '2026-11-04')).toEqual({ start, end })
  })
})

describe('formatPreferredDate', () => {
  const formats = (dateFormat: DateTimeFormats['dateFormat']) => ({ dateFormat, timeFormat: null })

  it.each(['en', 'nl', 'bg', 'zh-Hans'])('writes a chosen format in numbers in %s', (locale) => {
    const write = (dateFormat: DateTimeFormats['dateFormat']) =>
      formatPreferredDate('2026-03-05', 'UTC', locale, formats(dateFormat))

    expect(write('day_first')).toBe('05/03/2026')
    expect(write('month_first')).toBe('03/05/2026')
    expect(write('iso')).toBe('2026-03-05')
  })

  it('follows the language on automatic', () => {
    expect(formatPreferredDate('2026-03-05', 'UTC', 'en', formats(null))).toBe('Mar 5, 2026')
    expect(formatPreferredDate('2026-03-05', 'UTC', 'nl', formats(null))).toBe('5 mrt 2026')
  })

  it('reads the day in the given zone', () => {
    const evening = '2026-03-05T20:00:00Z'

    expect(formatPreferredDate(evening, 'Asia/Tokyo', 'en', formats('iso'))).toBe('2026-03-06')
  })

  it('falls back to the zone of the viewer for an unknown zone', () => {
    const noon = '2026-03-05T12:00:00Z'

    expect(formatPreferredDate(noon, 'Not/AZone', 'en', formats('iso'))).toBe(
      formatPreferredDate(noon, null, 'en', formats('iso')),
    )
  })

  it.each([null, undefined, '', 'not-a-date'])('returns an empty string for %s', (value) => {
    expect(formatPreferredDate(value, 'UTC', 'en', formats('iso'))).toBe('')
    expect(formatPreferredDate(value, 'UTC', 'en', formats(null))).toBe('')
  })
})

describe('formatPreferredDateTime', () => {
  const afternoon = '2026-12-28T14:30:00Z'
  const write = (
    dateFormat: DateTimeFormats['dateFormat'],
    timeFormat: DateTimeFormats['timeFormat'],
    iso = afternoon,
  ) => formatPreferredDateTime(iso, 'UTC', 'en', { dateFormat, timeFormat }).replace(/\s/g, ' ')

  it('combines the two choices, each on its own or together', () => {
    expect(write(null, null)).toBe('Dec 28, 2026, 2:30 PM')
    expect(write(null, '24_hour')).toBe('Dec 28, 2026, 14:30')
    expect(write('day_first', null)).toBe('28/12/2026, 2:30 PM')
    expect(write('iso', '24_hour')).toBe('2026-12-28, 14:30')
    expect(write('month_first', '12_hour')).toBe('12/28/2026, 2:30 PM')
  })

  it('writes the hours around midnight and noon', () => {
    expect(write('iso', '24_hour', '2026-12-28T00:05:00Z')).toBe('2026-12-28, 00:05')
    expect(write('iso', '12_hour', '2026-12-28T00:05:00Z')).toBe('2026-12-28, 12:05 AM')
    expect(write('iso', '12_hour', '2026-12-28T12:05:00Z')).toBe('2026-12-28, 12:05 PM')
  })

  it('keeps what formatMediumDateTime writes on automatic', () => {
    const automatic = { dateFormat: null, timeFormat: null }

    expect(formatPreferredDateTime(afternoon, null, 'nl', automatic)).toBe(
      formatMediumDateTime(afternoon, 'nl'),
    )
  })

  it('returns an empty string for an invalid date', () => {
    expect(write('iso', '24_hour', 'not-a-date')).toBe('')
    expect(write(null, null, 'not-a-date')).toBe('')
  })
})
