import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import { SearchInput } from '@/components/ui/search-input'

function mountSearch(modelValue: string) {
  return mount(SearchInput, {
    props: { modelValue, placeholder: 'Search by nickname', clearLabel: 'Clear search' },
  })
}

describe('SearchInput', () => {
  it('names the field after its placeholder and passes on what is typed', async () => {
    const wrapper = mountSearch('')
    const input = wrapper.get('input[type="search"]')

    expect(input.attributes('aria-label')).toBe('Search by nickname')
    await input.setValue('road')
    expect(wrapper.emitted('update:modelValue')).toEqual([['road']])
  })

  it('offers to clear only a filled field, and leaves the clearing to its owner', async () => {
    expect(mountSearch('').find('button').exists()).toBe(false)

    const wrapper = mountSearch('road')
    await wrapper.get('button[aria-label="Clear search"]').trigger('click')
    expect(wrapper.emitted('clear')).toHaveLength(1)
  })
})
