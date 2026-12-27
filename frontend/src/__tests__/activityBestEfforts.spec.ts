import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import type { Units } from '@/features/activities/utils/format'
import type { Schemas } from '@/types'

import ActivityBestEfforts from '@/features/activities/components/ActivityBestEfforts.vue'
import { mapActivityBestEffort } from '@/features/activities/services/bestEfforts'
import { BEST_EFFORTS_ANCHOR } from '@/features/activities/utils/records'
import i18n from '@/i18n'
import { makeActivityBestEffortDto } from './fixtures/bestEfforts'

const NONE: Partial<Schemas['ActivityBestEffortRead']> = {
  elapsed_seconds: null,
  distance_meters: null,
  start_offset_seconds: null,
  end_offset_seconds: null,
}

function mountCard(rows: Partial<Schemas['ActivityBestEffortRead']>[], units: Units = 'metric') {
  return mount(ActivityBestEfforts, {
    props: {
      efforts: rows.map((row) => mapActivityBestEffort(makeActivityBestEffortDto(row))),
      units,
    },
    global: { plugins: [i18n] },
  })
}

const headings = (wrapper: ReturnType<typeof mountCard>) =>
  wrapper.findAll('thead th').map((heading) => heading.text())

const rowsOf = (wrapper: ReturnType<typeof mountCard>) =>
  wrapper
    .findAll('tbody tr')
    .map((row) => row.findAll('th, td').map((cell) => cell.text().replace(/\s+/g, ' ')))

describe('ActivityBestEfforts', () => {
  it('can be linked to', () => {
    expect(mountCard([{}]).attributes('id')).toBe(BEST_EFFORTS_ANCHOR)
  })

  it('shows the place, time, pace and section of a run', () => {
    const wrapper = mountCard([{ rank_when_set: 1 }])

    expect(wrapper.get('h2').text()).toBe('Best efforts')
    expect(headings(wrapper)).toEqual(['Record', 'Result', 'Section'])
    expect(rowsOf(wrapper)).toEqual([
      ['5 km Personal record', '20:00 4:00 min/km', '01:05 – 21:05'],
    ])
  })

  it('shows the speed of a ride and the watts of a power record', () => {
    const wrapper = mountCard([
      { record_type: 'bike_40k', elapsed_seconds: 3600, distance_meters: 40000 },
      {
        ...NONE,
        record_type: 'bike_power_20min',
        average_power_watts: 251.6,
        duration_seconds: 1200,
        start_offset_seconds: 0,
        end_offset_seconds: 1200,
      },
    ])

    expect(rowsOf(wrapper)).toEqual([
      ['40 km', '1:00:00 40.00 km/h', '01:05 – 21:05'],
      ['20 min power', '252 W', '00:00 – 20:00'],
    ])
  })

  it.each([
    [2, '2nd best'],
    [3, '3rd best'],
  ])('names the place %i in words', (rank_when_set, label) => {
    const wrapper = mountCard([{ rank_when_set }])

    expect(wrapper.get('[data-slot="badge"]').text()).toBe(label)
  })

  it('has no column for a section that no row has', () => {
    const wrapper = mountCard([
      {
        ...NONE,
        record_type: 'run_longest',
        distance_meters: 12000,
      },
    ])

    expect(headings(wrapper)).toEqual(['Record', 'Result'])
    expect(wrapper.find('[data-slot="badge"]').exists()).toBe(false)
    expect(rowsOf(wrapper)).toEqual([['Longest run', '12.00 km']])
  })

  it('shows -- for a value the owner hides, never 0 or NaN', () => {
    const wrapper = mountCard([
      { ...NONE, record_type: 'run_5k' },
      { ...NONE, record_type: 'bike_power_5s', average_power_watts: null },
      { record_type: 'run_1k' },
    ])

    expect(rowsOf(wrapper).slice(0, 2)).toEqual([
      ['5 km', '--', '--'],
      ['5 s power', '--', '--'],
    ])
    expect(wrapper.text()).not.toContain('NaN')
    expect(wrapper.text()).not.toContain('00:00')
  })

  it('converts the values and not the record names to imperial', () => {
    const wrapper = mountCard(
      [
        { record_type: 'run_5k' },
        { record_type: 'bike_40k', elapsed_seconds: 3600, distance_meters: 40000 },
        { ...NONE, record_type: 'bike_longest', distance_meters: 120000 },
        { ...NONE, record_type: 'bike_most_elevation', elevation_gain_meters: 1500 },
        { ...NONE, record_type: 'swim_pool_longest', distance_meters: 2000 },
      ],
      'imperial',
    )

    expect(rowsOf(wrapper).map(([name, result]) => [name, result])).toEqual([
      ['5 km', '20:00 6:26 min/mi'],
      ['40 km', '1:00:00 24.85 mph'],
      ['Longest ride', '74.56 mi'],
      ['Most elevation gain', '4,921 ft'],
      ['Longest pool swim', '2,187 yd'],
    ])
  })
})
