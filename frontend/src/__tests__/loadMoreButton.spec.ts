import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import i18n from '@/i18n'
import LoadMoreButton from '@/components/LoadMoreButton.vue'

function mountButton(pending: boolean) {
  return mount(LoadMoreButton, { props: { pending }, global: { plugins: [i18n] } })
}

describe('LoadMoreButton', () => {
  it('asks for more', async () => {
    const wrapper = mountButton(false)

    await wrapper.trigger('click')

    expect(wrapper.text()).toBe(i18n.global.t('app.loadMore'))
    expect(wrapper.emitted('load')).toHaveLength(1)
  })

  it('keeps its label and cannot be used again while more loads', () => {
    const wrapper = mountButton(true)

    expect(wrapper.text()).toBe(i18n.global.t('app.loadMore'))
    expect(wrapper.attributes('disabled')).toBeDefined()
    expect(wrapper.find('.animate-spin').exists()).toBe(true)
  })
})
