import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import UserAvatar from '@/components/UserAvatar.vue'

describe('UserAvatar', () => {
  it('keeps the photo a fixed-size circle that a flex row cannot squeeze', () => {
    const wrapper = mount(UserAvatar, {
      props: { src: 'https://example.test/a.webp', alt: 'Ada', sizeClass: 'size-10' },
    })

    const classes = wrapper.get('img').classes()
    expect(classes).toEqual(
      expect.arrayContaining(['shrink-0', 'rounded-full', 'object-cover', 'size-10']),
    )
  })
})
