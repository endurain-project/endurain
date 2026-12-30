import { afterEach, describe, expect, it } from 'vitest'

import { zoneColor } from '@/features/activities/utils/zones'

describe('zoneColor', () => {
  afterEach(() => {
    document.documentElement.style.cssText = ''
  })

  it('reads the five zones from the design tokens', () => {
    const root = document.documentElement
    root.style.setProperty('--color-info', '#111111')
    root.style.setProperty('--color-goal', '#222222')
    root.style.setProperty('--color-effort', '#333333')
    root.style.setProperty('--color-hr-zone-4', '#444444')
    root.style.setProperty('--color-hr', '#555555')
    expect([1, 2, 3, 4, 5].map((zone) => zoneColor(zone, 5))).toEqual([
      '#111111',
      '#222222',
      '#333333',
      '#444444',
      '#555555',
    ])
  })

  it('falls back to orange for zone 4 when its token is unset', () => {
    expect(zoneColor(4, 5)).toBe('#f97316')
  })

  it('clamps a zone out of range to the nearest end', () => {
    expect(zoneColor(9, 5)).toBe('#e24b4a')
    expect(zoneColor(0, 5)).toBe('#378add')
  })

  it('gives seven zones seven distinct values, the ends being the first and last tokens', () => {
    const colors = [1, 2, 3, 4, 5, 6, 7].map((zone) => zoneColor(zone, 7))
    expect(new Set(colors).size).toBe(7)
    expect(colors[0]).toBe('#378add')
    expect(colors[6]).toBe('#e24b4a')
    expect(colors[3]).toBe('#ef9f27')
  })

  it('mixes neighbouring tokens in oklch for the zones between two stops', () => {
    expect(zoneColor(2, 7)).toBe('color-mix(in oklch, #378add 33.33%, #639922)')
  })

  it('spreads three zones over the ramp', () => {
    expect([1, 2, 3].map((zone) => zoneColor(zone, 3))).toEqual(['#378add', '#ef9f27', '#e24b4a'])
  })

  it('gives a single zone the first colour', () => {
    expect(zoneColor(1, 1)).toBe('#378add')
  })
})
