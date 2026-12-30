import { beforeEach, describe, expect, it } from 'vitest'

import {
  MAX_SHOWN_METRICS,
  useCalendarMetrics,
} from '@/features/calendar/composables/useCalendarMetrics'
import { DAY_METRICS } from '@/features/calendar/dayMetrics'
import { clearUserScopedStorage, getStorageItem, setStorageItem } from '@/lib/storage'

beforeEach(() => localStorage.clear())

describe('useCalendarMetrics', () => {
  it('starts with training and recovery, and with nothing sensitive', () => {
    const { shown, focused } = useCalendarMetrics()

    expect(shown.value).toEqual(['load', 'form', 'sleep', 'hrv'])
    expect(focused.value).toBe('load')
    const optIn = DAY_METRICS.filter((metric) => metric.optIn).map((metric) => metric.id)
    expect(optIn).toEqual(['fasting', 'poop'])
    expect(shown.value.some((id) => optIn.includes(id))).toBe(false)
  })

  it('remembers the choice on the device, across a sign-out', () => {
    const first = useCalendarMetrics()
    first.shown.value = ['steps']
    first.focused.value = 'weight'
    clearUserScopedStorage()

    const second = useCalendarMetrics()
    expect(second.shown.value).toEqual(['steps'])
    expect(second.focused.value).toBe('weight')
  })

  it('keeps an empty choice, and drops what it does not know or cannot fit', () => {
    setStorageItem('calendarMetrics', [])
    expect(useCalendarMetrics().shown.value).toEqual([])

    setStorageItem('calendarMetrics', ['gone', 'load', 'form', 'sleep', 'hrv', 'steps'])
    setStorageItem('calendarMetric', 'gone')
    const { shown, focused } = useCalendarMetrics()
    expect(shown.value).toEqual(['load', 'form', 'sleep', 'hrv'])
    expect(shown.value).toHaveLength(MAX_SHOWN_METRICS)
    expect(focused.value).toBe('load')
    expect(getStorageItem('calendarMetrics')).toHaveLength(6)
  })
})
