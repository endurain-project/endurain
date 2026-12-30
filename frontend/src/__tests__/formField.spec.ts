import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import { FormField } from '@/components/ui/form-field'

/** Mounts a narrow field with a control and the given message under it. */
function mountNarrow(message: { hint: string } | { error: string }) {
  return mount(FormField, {
    props: { label: 'Name', narrow: true, ...message },
    slots: { default: '<input data-testid="control" />' },
  })
}

describe('FormField', () => {
  it.each([{ hint: 'A long explanation' }, { error: 'A long problem' }])(
    'keeps the control narrow and gives the text under it the full width: %o',
    (message) => {
      const wrapper = mountNarrow(message)

      const narrow = wrapper.get('.sm\\:max-w-xs')
      expect(narrow.find('[data-testid="control"]').exists()).toBe(true)
      expect(narrow.text()).toBe('')
      expect(wrapper.text()).toContain(Object.values(message)[0])
    },
  )

  it('leaves the control at full width by default', () => {
    const wrapper = mount(FormField, { props: { label: 'Name' }, slots: { default: '<input />' } })

    expect(wrapper.find('.sm\\:max-w-xs').exists()).toBe(false)
  })
})
