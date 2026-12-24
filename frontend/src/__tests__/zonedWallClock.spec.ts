import { describe, expect, it } from 'vitest'

import { isoToZonedWallClock, isValidTimeZone, zonedWallClockToIso } from '@/utils/datetime'

describe('isValidTimeZone', () => {
  it('accepts IANA names and refuses anything else', () => {
    expect(isValidTimeZone('Europe/Lisbon')).toBe(true)
    expect(isValidTimeZone('UTC')).toBe(true)
    expect(isValidTimeZone('Mars/Olympus_Mons')).toBe(false)
    expect(isValidTimeZone('')).toBe(false)
  })
})

describe('zonedWallClockToIso', () => {
  it('reads the wall clock in the given zone, whatever the browser zone is', () => {
    // Lisbon is on UTC+1 in summer and UTC+0 in winter.
    expect(zonedWallClockToIso('2026-06-01', '07:30', 'Europe/Lisbon')).toBe(
      '2026-06-01T07:30:00+01:00',
    )
    expect(zonedWallClockToIso('2026-01-15', '07:30', 'Europe/Lisbon')).toBe(
      '2026-01-15T07:30:00+00:00',
    )
    expect(zonedWallClockToIso('2026-06-01', '07:30', 'Asia/Tokyo')).toBe(
      '2026-06-01T07:30:00+09:00',
    )
    expect(zonedWallClockToIso('2026-06-01', '07:30', 'America/New_York')).toBe(
      '2026-06-01T07:30:00-04:00',
    )
  })

  it('names the instant the wall clock means in that zone', () => {
    const iso = zonedWallClockToIso('2026-06-01', '07:30', 'Asia/Tokyo')
    expect(new Date(iso!).toISOString()).toBe('2026-05-31T22:30:00.000Z')
  })

  it('keeps the half-hour and quarter-hour offsets of zones that have them', () => {
    expect(zonedWallClockToIso('2026-06-01', '07:30', 'Asia/Kolkata')).toBe(
      '2026-06-01T07:30:00+05:30',
    )
    expect(zonedWallClockToIso('2026-06-01', '07:30', 'Asia/Kathmandu')).toBe(
      '2026-06-01T07:30:00+05:45',
    )
  })

  it('takes seconds when given them', () => {
    expect(zonedWallClockToIso('2026-06-01', '07:30:15', 'UTC')).toBe('2026-06-01T07:30:15+00:00')
  })

  it('uses the offset in force on the day, either side of a clock change', () => {
    // Clocks in New York go forward at 02:00 on 2026-03-08 and back at 02:00 on 2026-11-01.
    expect(zonedWallClockToIso('2026-03-08', '01:59', 'America/New_York')).toBe(
      '2026-03-08T01:59:00-05:00',
    )
    expect(zonedWallClockToIso('2026-03-08', '03:00', 'America/New_York')).toBe(
      '2026-03-08T03:00:00-04:00',
    )
    expect(zonedWallClockToIso('2026-11-01', '00:59', 'America/New_York')).toBe(
      '2026-11-01T00:59:00-04:00',
    )
    expect(zonedWallClockToIso('2026-11-01', '02:00', 'America/New_York')).toBe(
      '2026-11-01T02:00:00-05:00',
    )
  })

  it('refuses a wall clock the clocks skip over', () => {
    expect(zonedWallClockToIso('2026-03-08', '02:30', 'America/New_York')).toBeNull()
    // Lisbon skips 01:00-02:00 on 2026-03-29.
    expect(zonedWallClockToIso('2026-03-29', '01:30', 'Europe/Lisbon')).toBeNull()
  })

  it('reads a wall clock that happens twice as its first occurrence', () => {
    // 01:30 on 2026-11-01 in New York happens at -04:00 and again at -05:00.
    expect(zonedWallClockToIso('2026-11-01', '01:30', 'America/New_York')).toBe(
      '2026-11-01T01:30:00-04:00',
    )
    // Lisbon repeats 01:30 on 2026-10-25.
    expect(zonedWallClockToIso('2026-10-25', '01:30', 'Europe/Lisbon')).toBe(
      '2026-10-25T01:30:00+01:00',
    )
  })

  it('handles a zone east of UTC+12 and a date line crossing', () => {
    expect(zonedWallClockToIso('2026-06-01', '00:30', 'Pacific/Kiritimati')).toBe(
      '2026-06-01T00:30:00+14:00',
    )
    expect(zonedWallClockToIso('2026-06-01', '23:30', 'Pacific/Pago_Pago')).toBe(
      '2026-06-01T23:30:00-11:00',
    )
  })

  it('refuses malformed input, an impossible date and an unknown zone', () => {
    expect(zonedWallClockToIso('2026-02-31', '07:30', 'UTC')).toBeNull()
    expect(zonedWallClockToIso('2026-06-01', '24:00', 'UTC')).toBeNull()
    expect(zonedWallClockToIso('2026-06-01', '07:60', 'UTC')).toBeNull()
    expect(zonedWallClockToIso('06/01/2026', '07:30', 'UTC')).toBeNull()
    expect(zonedWallClockToIso('2026-06-01', '7:30', 'UTC')).toBeNull()
    expect(zonedWallClockToIso('2026-06-01', '07:30', 'Mars/Olympus_Mons')).toBeNull()
  })
})

describe('isoToZonedWallClock', () => {
  it('reads the date and time an instant shows in the zone', () => {
    expect(isoToZonedWallClock('2026-05-31T22:30:00Z', 'Asia/Tokyo')).toEqual({
      date: '2026-06-01',
      time: '07:30',
    })
    expect(isoToZonedWallClock('2026-06-01T07:30:00+01:00', 'Europe/Lisbon')).toEqual({
      date: '2026-06-01',
      time: '07:30',
    })
  })

  it('shows midnight as 00:00, not 24:00', () => {
    expect(isoToZonedWallClock('2026-06-01T00:00:00Z', 'UTC')).toEqual({
      date: '2026-06-01',
      time: '00:00',
    })
  })

  it('round-trips with zonedWallClockToIso', () => {
    const iso = zonedWallClockToIso('2026-11-01', '03:15', 'America/New_York')!
    expect(isoToZonedWallClock(iso, 'America/New_York')).toEqual({
      date: '2026-11-01',
      time: '03:15',
    })
  })

  it('gives null for an unparseable instant or an unknown zone', () => {
    expect(isoToZonedWallClock('not a date', 'UTC')).toBeNull()
    expect(isoToZonedWallClock('2026-06-01T07:30:00Z', 'Mars/Olympus_Mons')).toBeNull()
  })
})
