import { afterEach, describe, expect, it, vi } from 'vitest'

import { scrollBehavior } from '@/lib/motion'
import router from '@/router'

function preferReducedMotion(reduce: boolean): void {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({ matches: reduce && query.includes('prefers-reduced-motion') })),
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('scrollBehavior', () => {
  it('is smooth by default and instant when reduced motion is requested', () => {
    preferReducedMotion(false)
    expect(scrollBehavior()).toBe('smooth')
    preferReducedMotion(true)
    expect(scrollBehavior()).toBe('auto')
  })
})

describe('router scroll behaviour', () => {
  it.each([
    [false, 'smooth'],
    [true, 'auto'],
  ])('scrolls to a hash target (reduced motion %s) with %s', (reduce, behavior) => {
    preferReducedMotion(reduce)
    const el = document.createElement('section')
    el.id = 'comments'
    document.body.append(el)
    const to = { hash: '#comments' } as Parameters<
      NonNullable<typeof router.options.scrollBehavior>
    >[0]
    const from = {} as typeof to

    const position = router.options.scrollBehavior!(to, from, null)

    expect(position).toEqual({ el, behavior })
    el.remove()
  })
})
