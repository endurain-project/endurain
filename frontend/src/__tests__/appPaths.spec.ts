import { describe, expect, it } from 'vitest'

import router from '@/router'
import { APP_PATH_PATTERNS, APP_ROOT_SEGMENTS } from '@/router/appPaths'

/**
 * Tells whether the service worker answers a page load with the app shell.
 *
 * @param pathAndSearch - Path and query, which is what Workbox matches.
 * @returns Whether a pattern matches.
 */
function isAppPath(pathAndSearch: string): boolean {
  return APP_PATH_PATTERNS.some((pattern) => pattern.test(pathAndSearch))
}

const routePaths = router
  .getRoutes()
  .filter((route) => route.name !== 'not-found')
  .map((route) => route.path)

describe('app paths', () => {
  it('lists exactly the first segments of the routes', () => {
    const segments = new Set(routePaths.map((path) => path.split('/')[1]).filter(Boolean))

    expect([...APP_ROOT_SEGMENTS].sort()).toEqual([...segments].sort())
  })

  it.each(routePaths)('covers the route %s', (path) => {
    const address = path.replace(/:\w+/g, '1')

    expect(isAppPath(address)).toBe(true)
    expect(isAppPath(`${address}?tab=1`)).toBe(true)
  })

  it('ignores letter case and a trailing slash, as the router does', () => {
    expect(isAppPath('/Activities/')).toBe(true)
  })

  it.each([
    '/other-app',
    '/other-app/activities',
    '/other-app?redirect=/activities',
    '/activities-other',
    '/env.js',
    '/api/v1/about',
    '/ws',
    '/.well-known/security.txt',
  ])('leaves %s to the network', (path) => {
    expect(isAppPath(path)).toBe(false)
  })
})
