import { describe, expect, it } from 'vitest'

import { mount, RouterLinkStub } from '@vue/test-utils'

import type { Schemas } from '@/types'

import ActivityRecordBanner from '@/features/activities/components/ActivityRecordBanner.vue'
import { mapActivityRecord } from '@/features/activities/services/bestEfforts'
import i18n from '@/i18n'
import { activityUuid } from './fixtures/activity'
import { makeActivityRecordDto } from './fixtures/bestEfforts'

function mountBanner(records: Partial<Schemas['ActivityRecordEmbedded']>[]) {
  return mount(ActivityRecordBanner, {
    props: {
      records: records.map((record) => mapActivityRecord(makeActivityRecordDto(record))),
      units: 'metric',
    },
    global: { plugins: [i18n], stubs: { RouterLink: RouterLinkStub } },
  })
}

const textOf = (wrapper: ReturnType<typeof mountBanner>) => wrapper.text().replace(/\s+/g, ' ')

describe('ActivityRecordBanner', () => {
  it('names the record with its time and pace', () => {
    const wrapper = mountBanner([{}])

    expect(textOf(wrapper)).toBe('Personal record5 km20:00 4:00 min/km')
  })

  it.each([
    [2, '2nd best'],
    [3, '3rd best'],
  ])('is quieter for the place %i', (rank_when_set, label) => {
    const wrapper = mountBanner([{ rank_when_set }])

    expect(wrapper.text()).toContain(label)
    expect(wrapper.classes()).not.toContain('bg-goal/10')
    expect(mountBanner([{}]).classes()).toContain('bg-goal/10')
  })

  it('shows the first place and counts the others', () => {
    const wrapper = mountBanner([
      { record_type: 'run_longest', elapsed_seconds: null, distance_meters: 12000 },
      { record_type: 'run_1k', rank_when_set: 2 },
      { record_type: 'run_400m', rank_when_set: 3 },
    ])

    expect(wrapper.text()).toContain('Longest run')
    expect(wrapper.text()).toContain('12.00 km')
    expect(wrapper.text()).toContain('+2 more in the top 3')
    expect(wrapper.text()).not.toContain('400 m')
  })

  it('opens the best efforts of the activity that holds the record, a leg included', () => {
    const wrapper = mountBanner([{ activity_id: activityUuid(9) }])

    expect(wrapper.getComponent(RouterLinkStub).props('to')).toEqual({
      name: 'activity',
      params: { id: activityUuid(9) },
      hash: '#best-efforts',
    })
  })

  it('shows nothing without a place', () => {
    expect(mountBanner([]).find('[data-testid="activity-record-banner"]').exists()).toBe(false)
  })
})
