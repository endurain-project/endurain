import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import { Sparkline } from '@/components/ui/sparkline'
import { dailyValues } from '@/features/health/utils/healthTrend'
import { formatRelativeDay } from '@/utils/datetime'

function pathOf(values: (number | null)[]): string | undefined {
  return mount(Sparkline, { props: { values } }).find('path').attributes('d')
}

describe('Sparkline', () => {
  it('draws the lowest value at the bottom and the highest at the top', () => {
    expect(pathOf([1, 3])).toBe('M0 21l0 0L100 3')
  })

  it('starts a new segment after a gap, so a value alone shows as a dot', () => {
    expect(pathOf([1, null, 3, 2])).toBe('M0 21l0 0M66.66666666666667 3l0 0L100 12')
  })

  it('draws a flat series across the middle', () => {
    expect(pathOf([5, 5])).toBe('M0 12l0 0L100 12')
  })

  it('draws nothing without a value', () => {
    expect(
      mount(Sparkline, { props: { values: [null, null] } })
        .find('svg')
        .exists(),
    ).toBe(false)
  })

  it('is hidden from assistive technology', () => {
    expect(
      mount(Sparkline, { props: { values: [1, 2] } })
        .get('svg')
        .attributes('aria-hidden'),
    ).toBe('true')
  })
})

describe('dailyValues', () => {
  it('lays the points over the days ending today, oldest first, null for a day without one', () => {
    const points = [
      { date: '2026-10-30', value: 3 },
      { date: '2026-10-28', value: 1 },
      { date: '2026-10-20', value: 9 },
    ]

    expect(dailyValues(points, '2026-10-30', 4)).toEqual([null, 1, null, 3])
  })
})

describe('formatRelativeDay', () => {
  it.each([
    ['2026-10-30', 'today'],
    ['2026-10-29', 'yesterday'],
    ['2026-10-27', '3 days ago'],
  ])('describes %s from 2026-10-30 as %s', (day, phrase) => {
    expect(formatRelativeDay(day, '2026-10-30', 'en')).toBe(phrase)
  })

  it('follows the locale', () => {
    expect(formatRelativeDay('2026-10-29', '2026-10-30', 'pt-PT')).toBe('ontem')
  })
})
