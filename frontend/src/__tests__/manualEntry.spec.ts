import { describe, expect, it } from 'vitest'

import {
  convertDistanceText,
  emptyMeasuredValues,
  isManualEntry,
  measuredChanges,
  measuredValuesFromActivity,
  parseMeasured,
  parseRating,
  resolveEntryTimeZone,
  type MeasuredFormValues,
} from '@/features/activities/utils/manualEntry'

import { makeActivity } from './fixtures/activity'

/** Measured values that pass, as a metric runner in Lisbon would enter them. */
function values(overrides: Partial<MeasuredFormValues> = {}): MeasuredFormValues {
  return {
    date: '2026-06-01',
    time: '07:30',
    hours: '1',
    minutes: '15',
    seconds: '30',
    distance: '10',
    elevation: '120',
    calories: '600',
    ...overrides,
  }
}

const METRIC_RUN = { activityType: 'run', units: 'metric', timeZone: 'Europe/Lisbon' } as const

describe('isManualEntry', () => {
  it('is true only when the activity has sources and every one is manual', () => {
    expect(isManualEntry({ sourceKinds: ['manual'] })).toBe(true)
    expect(isManualEntry({ sourceKinds: ['manual', 'manual'] })).toBe(true)
    expect(isManualEntry({ sourceKinds: ['manual', 'file'] })).toBe(false)
    expect(isManualEntry({ sourceKinds: ['strava'] })).toBe(false)
  })

  it('is false when the sources are not known, as for anyone but the owner', () => {
    expect(isManualEntry({ sourceKinds: [] })).toBe(false)
  })
})

describe('resolveEntryTimeZone', () => {
  it('prefers the profile timezone', () => {
    expect(resolveEntryTimeZone('Asia/Tokyo')).toBe('Asia/Tokyo')
  })

  it('falls back to the browser timezone when the profile has none or an unknown one', () => {
    const browser = Intl.DateTimeFormat().resolvedOptions().timeZone
    expect(resolveEntryTimeZone(null)).toBe(browser)
    expect(resolveEntryTimeZone(undefined)).toBe(browser)
    expect(resolveEntryTimeZone('Mars/Olympus_Mons')).toBe(browser)
  })
})

describe('emptyMeasuredValues', () => {
  it('starts now in the given timezone, with nothing else filled in', () => {
    const now = new Date('2026-05-31T22:30:00Z')
    expect(emptyMeasuredValues('Asia/Tokyo', now)).toEqual({
      date: '2026-06-01',
      time: '07:30',
      hours: '',
      minutes: '',
      seconds: '',
      distance: '',
      elevation: '',
      calories: '',
    })
  })
})

describe('parseMeasured', () => {
  it('reads metric values into metres, seconds and an offset start in the given timezone', () => {
    const { parsed, errors } = parseMeasured(values(), METRIC_RUN)

    expect(errors).toEqual({})
    expect(parsed).toEqual({
      startTime: '2026-06-01T07:30:00+01:00',
      durationSeconds: 4530,
      distance: 10000,
      elevationGain: 120,
      calories: 600,
    })
  })

  it('reads the start in the profile timezone, not the browser one', () => {
    const tokyo = parseMeasured(values(), { ...METRIC_RUN, timeZone: 'Asia/Tokyo' })
    expect(tokyo.parsed?.startTime).toBe('2026-06-01T07:30:00+09:00')
  })

  it('converts miles and feet to metres', () => {
    const { parsed } = parseMeasured(values({ distance: '6.2', elevation: '400' }), {
      ...METRIC_RUN,
      units: 'imperial',
    })

    expect(parsed?.distance).toBe(9978)
    expect(parsed?.elevationGain).toBe(122)
  })

  it('reads a swim in metres, or in yards for the imperial system', () => {
    const swim = { activityType: 'lap_swimming', timeZone: 'UTC' } as const
    expect(
      parseMeasured(values({ distance: '1500' }), { ...swim, units: 'metric' }).parsed?.distance,
    ).toBe(1500)
    expect(
      parseMeasured(values({ distance: '1000' }), { ...swim, units: 'imperial' }).parsed?.distance,
    ).toBe(914)
  })

  it('leaves empty optional fields null and takes empty minutes or seconds as zero', () => {
    const { parsed } = parseMeasured(
      values({ hours: '', minutes: '45', seconds: '', distance: '', elevation: '', calories: '' }),
      METRIC_RUN,
    )

    expect(parsed).toMatchObject({
      durationSeconds: 2700,
      distance: null,
      elevationGain: null,
      calories: null,
    })
  })

  it('asks for a start and a duration', () => {
    const { parsed, errors } = parseMeasured(
      values({ date: '', hours: '', minutes: '', seconds: '' }),
      METRIC_RUN,
    )

    expect(parsed).toBeNull()
    expect(errors).toEqual({
      start: 'activities.measured.error.startRequired',
      duration: 'activities.measured.error.durationRequired',
    })
  })

  it('refuses a start the clocks skip, with a message of its own', () => {
    const { errors } = parseMeasured(values({ date: '2026-03-29', time: '01:30' }), METRIC_RUN)
    expect(errors.start).toBe('activities.measured.error.startInvalid')
  })

  it('refuses a duration that is not whole numbers or that is over a week', () => {
    expect(parseMeasured(values({ minutes: '1.5' }), METRIC_RUN).errors.duration).toBe(
      'activities.measured.error.durationInvalid',
    )
    expect(parseMeasured(values({ minutes: '-5' }), METRIC_RUN).errors.duration).toBe(
      'activities.measured.error.durationInvalid',
    )
    expect(
      parseMeasured(values({ hours: '168', minutes: '0', seconds: '1' }), METRIC_RUN).errors
        .duration,
    ).toBe('activities.measured.error.durationTooLong')
    expect(
      parseMeasured(values({ hours: '168', minutes: '0', seconds: '0' }), METRIC_RUN).errors,
    ).toEqual({})
  })

  it('refuses a negative or non-numeric distance, elevation and calories', () => {
    const { errors } = parseMeasured(
      values({ distance: '-1', elevation: 'abc', calories: '10.5' }),
      METRIC_RUN,
    )

    expect(errors).toEqual({
      distance: 'activities.measured.error.distanceInvalid',
      elevation: 'activities.measured.error.elevationInvalid',
      calories: 'activities.measured.error.caloriesInvalid',
    })
  })
})

describe('parseRating', () => {
  it('reads a whole number in range, and an empty input as no rating', () => {
    expect(parseRating('50', 10, 100)).toEqual({ value: 50 })
    expect(parseRating('', 10, 100)).toEqual({ value: null })
    expect(parseRating('0', 0, 100)).toEqual({ value: 0 })
  })

  it('refuses a number out of range or not whole', () => {
    expect(parseRating('5', 10, 100)).toBeNull()
    expect(parseRating('101', 10, 100)).toBeNull()
    expect(parseRating('55.5', 10, 100)).toBeNull()
    expect(parseRating('abc', 10, 100)).toBeNull()
  })
})

describe('measuredValuesFromActivity', () => {
  it('shows the activity in the timezone it is read in and in the user units', () => {
    const activity = makeActivity({
      startTime: '2026-06-01T06:30:00Z',
      totalElapsedTime: 4530,
      distance: 10000,
      elevationGain: 120,
      calories: 600,
    })

    expect(measuredValuesFromActivity(activity, 'metric', 'Europe/Lisbon')).toEqual({
      date: '2026-06-01',
      time: '07:30',
      hours: '1',
      minutes: '15',
      seconds: '30',
      distance: '10',
      elevation: '120',
      calories: '600',
    })
    expect(measuredValuesFromActivity(activity, 'imperial', 'Europe/Lisbon')).toMatchObject({
      distance: '6.21',
      elevation: '393.7',
    })
  })

  it('leaves empty what the activity does not have', () => {
    const activity = makeActivity({ distance: 0, elevationGain: null, calories: null })
    expect(measuredValuesFromActivity(activity, 'metric', 'UTC')).toMatchObject({
      distance: '',
      elevation: '',
      calories: '',
    })
  })
})

describe('convertDistanceText', () => {
  it('re-expresses the distance when the sport changes its unit', () => {
    // A 1500 m swim is 1.5 km on foot, and 1 mile is 1760 yards (rounded) in the pool.
    expect(convertDistanceText('1500', 'lap_swimming', 'run', 'metric')).toBe('1.5')
    expect(convertDistanceText('1.5', 'run', 'lap_swimming', 'metric')).toBe('1500')
    expect(convertDistanceText('1', 'run', 'lap_swimming', 'imperial')).toBe('1760')
  })

  it('leaves the text as it is when the unit is the same or the text is not a number', () => {
    expect(convertDistanceText('10', 'run', 'ride', 'metric')).toBe('10')
    expect(convertDistanceText('1500', 'lap_swimming', 'open_water_swimming', 'metric')).toBe(
      '1500',
    )
    expect(convertDistanceText('', 'run', 'lap_swimming', 'metric')).toBe('')
    expect(convertDistanceText('abc', 'run', 'lap_swimming', 'metric')).toBe('abc')
  })
})

describe('measuredChanges', () => {
  const seeded = values()
  const parsedOf = (form: MeasuredFormValues) => parseMeasured(form, METRIC_RUN).parsed!

  it('sends nothing for fields the athlete did not touch', () => {
    expect(measuredChanges(seeded, seeded, parsedOf(seeded))).toEqual({ changes: {}, errors: {} })
  })

  it('sends only the fields that changed', () => {
    const now = values({ distance: '12', minutes: '20' })
    expect(measuredChanges(now, seeded, parsedOf(now)).changes).toEqual({
      distance: 12000,
      durationSeconds: 4830,
    })

    const later = values({ time: '08:00' })
    expect(measuredChanges(later, seeded, parsedOf(later)).changes).toEqual({
      startTime: '2026-06-01T08:00:00+01:00',
    })
  })

  it('takes a cleared distance as none', () => {
    const now = values({ distance: '' })
    expect(measuredChanges(now, seeded, parsedOf(now)).changes).toEqual({ distance: 0 })
  })

  it('refuses to clear elevation or calories, which the server cannot remove', () => {
    const now = values({ elevation: '', calories: '' })
    const result = measuredChanges(now, seeded, parsedOf(now))

    expect(result.changes).toEqual({})
    expect(result.errors).toEqual({
      elevation: 'activities.measured.error.cannotClear',
      calories: 'activities.measured.error.cannotClear',
    })
  })
})
