import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import { LockedPlaceholder } from '@/components/ui/locked-placeholder'

const message = 'Detail is available for the last 30 days'

describe('LockedPlaceholder', () => {
  it.each(['curve', 'bars', 'route', 'rows'] as const)(
    'keeps the %s shape from screen readers and the keyboard, and the message for everyone',
    (shape) => {
      const wrapper = mount(LockedPlaceholder, { props: { shape, message } })

      const drawing = wrapper.get('svg')
      expect(drawing.attributes('aria-hidden')).toBe('true')
      expect(drawing.attributes('focusable')).toBe('false')
      expect(drawing.element.children.length).toBeGreaterThan(0)
      expect(drawing.element.closest('a, button, [tabindex]')).toBeNull()
      const text = wrapper.get('[data-testid="detail-locked"]')
      expect(text.text()).toBe(message)
      expect(text.element.closest('[aria-hidden]')).toBeNull()
    },
  )

  it('draws the shape alone when the message is given elsewhere', () => {
    const wrapper = mount(LockedPlaceholder, { props: { shape: 'curve' } })

    expect(wrapper.find('svg').exists()).toBe(true)
    expect(wrapper.text()).toBe('')
  })
})
