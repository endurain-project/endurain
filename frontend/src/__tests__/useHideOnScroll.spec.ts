import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { effectScope, type EffectScope, type Ref } from 'vue'

import { useHideOnScroll } from '@/composables/useHideOnScroll'

/** Page of 3000px in a window of 800px, so it scrolls from 0 to 2200. */
const PAGE_HEIGHT = 3000
const WINDOW_HEIGHT = 800
const END = PAGE_HEIGHT - WINDOW_HEIGHT

let scope: EffectScope
let hidden: Readonly<Ref<boolean>>

function scrollTo(y: number): void {
  Object.defineProperty(window, 'scrollY', { value: y, configurable: true })
  window.dispatchEvent(new Event('scroll'))
}

beforeEach(() => {
  Object.defineProperty(window, 'scrollY', { value: 0, configurable: true })
  Object.defineProperty(window, 'innerHeight', { value: WINDOW_HEIGHT, configurable: true })
  Object.defineProperty(document.documentElement, 'scrollHeight', {
    value: PAGE_HEIGHT,
    configurable: true,
  })
  scope = effectScope()
  hidden = scope.run(() => useHideOnScroll())!
})

afterEach(() => {
  scope.stop()
  Reflect.deleteProperty(document.documentElement, 'scrollHeight')
})

describe('useHideOnScroll', () => {
  it('hides on the way down and shows on the way up', () => {
    expect(hidden.value).toBe(false)

    scrollTo(300)
    expect(hidden.value).toBe(true)

    scrollTo(250)
    expect(hidden.value).toBe(false)
  })

  it('ignores a jitter, but adds up a slow scroll', () => {
    scrollTo(4)
    expect(hidden.value).toBe(false)

    scrollTo(8)
    scrollTo(12)
    expect(hidden.value).toBe(true)

    scrollTo(9)
    expect(hidden.value).toBe(true)
  })

  it('shows at the top and at the end of the page, also while the page bounces past them', () => {
    scrollTo(300)
    scrollTo(-20)
    expect(hidden.value).toBe(false)

    scrollTo(300)
    expect(hidden.value).toBe(true)
    scrollTo(END)
    expect(hidden.value).toBe(false)
    scrollTo(END + 30)
    expect(hidden.value).toBe(false)
  })

  it('stops listening with its owner', () => {
    scope.stop()

    scrollTo(300)
    expect(hidden.value).toBe(false)
  })
})
