import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import ActivityTypeOptions from '@/features/activities/components/ActivityTypeOptions.vue'
import type { ActivityType } from '@/features/activities/types'
import { groupActivityTypes } from '@/features/activities/utils/activityCategories'
import { ACTIVITY_TYPE_LABEL_KEYS, isActivityType } from '@/features/activities/utils/activityType'
import i18n from '@/i18n'

const ALL_TYPES = Object.keys(ACTIVITY_TYPE_LABEL_KEYS).filter(isActivityType)

/** The section a type is listed in, by label key. */
function sectionsOf(type: ActivityType): string[] {
  return groupActivityTypes(ALL_TYPES)
    .filter((section) => section.types.includes(type))
    .map((section) => section.labelKey)
}

describe('groupActivityTypes', () => {
  it('lists every type in exactly one section', () => {
    const grouped = groupActivityTypes(ALL_TYPES).flatMap((section) => section.types)

    expect([...grouped].sort()).toEqual([...ALL_TYPES].sort())
  })

  it('lists a type of two categories in the more specific one', () => {
    expect(sectionsOf('mountaineering')).toEqual(['search.activityCategories.climbing'])
    expect(sectionsOf('snow_shoeing')).toEqual(['search.activityCategories.winterSports'])
  })

  it('leaves out empty sections and puts a type of no category last', () => {
    expect(groupActivityTypes(['soccer', 'surf', 'run'])).toEqual([
      { labelKey: 'search.activityCategories.running', types: ['run'] },
      { labelKey: 'search.activityCategories.waterSports', types: ['surf'] },
      { labelKey: 'home.sports.other', types: ['soccer'] },
    ])
  })

  it('has no section without types', () => {
    expect(groupActivityTypes([])).toEqual([])
  })
})

describe('ActivityTypeOptions', () => {
  it('draws a labelled group per section, its types sorted by label', () => {
    const wrapper = mount(ActivityTypeOptions, {
      props: { types: ['trail_run', 'walk', 'run', 'hike'] },
      global: { plugins: [i18n] },
    })

    expect(
      wrapper.findAll('optgroup').map((group) => ({
        label: group.attributes('label'),
        options: group.findAll('option').map((option) => [option.element.value, option.text()]),
      })),
    ).toEqual([
      {
        label: 'Running',
        options: [
          ['run', 'Run'],
          ['trail_run', 'Trail run'],
        ],
      },
      {
        label: 'Walking & hiking',
        options: [
          ['hike', 'Hike'],
          ['walk', 'Walk'],
        ],
      },
    ])
  })
})
