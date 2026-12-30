import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import i18n from '@/i18n'
import ActivitySortHeader from '@/features/activities/components/ActivitySortHeader.vue'

const t = i18n.global.t

function mountHeader(sortOrder: 'asc' | 'desc') {
  return mount(ActivitySortHeader, {
    props: { total: 12, sortBy: 'start_time', sortOrder },
    global: { plugins: [i18n] },
  })
}

describe('ActivitySortHeader', () => {
  it('shows how many activities there are and changes what they are sorted by', async () => {
    const wrapper = mountHeader('desc')
    expect(wrapper.text()).toContain(t('activities.list.resultCount', { count: 12 }))

    await wrapper.get('select').setValue('distance')

    expect(wrapper.emitted('update:sortBy')).toEqual([['distance']])
  })

  it('offers only the sort options it is given', async () => {
    const wrapper = mountHeader('desc')
    await wrapper.setProps({
      options: [{ value: 'distance', labelKey: 'activities.list.sort.distance' }],
    })

    expect(wrapper.findAll('option').map((option) => option.text())).toEqual([
      t('activities.list.sort.distance'),
    ])
  })

  it.each([
    ['desc', 'asc', 'descending'],
    ['asc', 'desc', 'ascending'],
  ] as const)('turns %s into %s', async (from, to, label) => {
    const wrapper = mountHeader(from)

    await wrapper.get(`button[aria-label="${t(`activities.list.sort.${label}`)}"]`).trigger('click')

    expect(wrapper.emitted('update:sortOrder')).toEqual([[to]])
  })
})
