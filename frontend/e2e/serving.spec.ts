import { type APIResponse } from '@playwright/test'

import { provisionUser } from './support/api'
import { SPLIT_LAYOUT } from './support/env'
import { expect, test } from './support/test'
import { signIn } from './support/ui'

/** The headers every response carries, whichever server sends it. */
const COMMON_HEADERS = {
  'x-content-type-options': 'nosniff',
  'x-frame-options': 'DENY',
  'x-xss-protection': '0',
  'permissions-policy': 'geolocation=(), microphone=(), camera=()',
  'cross-origin-opener-policy': 'same-origin',
  'cross-origin-resource-policy': 'same-site',
  'strict-transport-security': 'max-age=31536000; includeSubDomains',
}

/** Parses the Content-Security-Policy of a response into its directives. */
function policyOf(response: APIResponse): Record<string, string> {
  const policy = response.headers()['content-security-policy'] ?? ''
  return Object.fromEntries(
    policy.split(';').map((directive) => {
      const [name = '', ...sources] = directive.trim().split(/\s+/)
      return [name, sources.join(' ')]
    }),
  )
}

for (const path of ['/', '/activity/1']) {
  test(`the page at ${path} carries the security headers`, async ({ request }) => {
    const response = await request.get(path)

    expect(response.status()).toBe(200)
    expect(response.headers()).toMatchObject({
      ...COMMON_HEADERS,
      'referrer-policy': 'no-referrer',
      'cache-control': 'no-cache',
    })
    const { 'img-src': images, 'media-src': media, ...policy } = policyOf(response)
    expect(policy).toEqual({
      'default-src': "'self'",
      'style-src': "'self'",
      'script-src': "'self'",
      'connect-src':
        "'self' https://api.github.com https://*.openstreetmap.org https://*.stadiamaps.com",
      'base-uri': "'self'",
      'object-src': "'none'",
      'frame-ancestors': "'none'",
    })
    // The API names the tile servers; the web image does not know them.
    expect(images).toContain(SPLIT_LAYOUT ? 'https:' : 'https://*.openstreetmap.org')
    expect(images?.split(' ').includes('https:')).toBe(SPLIT_LAYOUT)
    expect(media).toBe(SPLIT_LAYOUT ? "'self' data: https:" : "'self' data:")
  })
}

test('a hashed asset carries the security headers', async ({ request }) => {
  const page = await (await request.get('/')).text()
  const asset = /\/assets\/[^"]+\.js/.exec(page)?.[0] ?? ''

  const response = await request.get(asset)

  expect(response.status()).toBe(200)
  expect(response.headers()).toMatchObject({
    ...COMMON_HEADERS,
    'referrer-policy': 'strict-origin-when-cross-origin',
  })
  if (SPLIT_LAYOUT) {
    expect(response.headers()['cache-control']).toBe('public, max-age=31536000, immutable')
  }
})

for (const path of ['/assets/missing.js', '/env.js', '/.well-known/openid-configuration']) {
  test(`${path} is a 404, not the app`, async ({ request }) => {
    const response = await request.get(path)

    expect(response.status()).toBe(404)
    expect(response.headers()).toMatchObject(COMMON_HEADERS)
    expect(response.headers()['cache-control'] ?? '').not.toContain('immutable')
    expect(await response.text()).not.toContain('id="app"')
  })
}

test('the API tells the app its address', async ({ request, baseURL }) => {
  const response = await request.get('/api/v1/public/client-config')

  expect(await response.json()).toEqual({ public_address: baseURL })
})

test('the app opens its realtime connection and breaks no policy', async ({ page }) => {
  const user = await provisionUser('realtime')
  const violations: string[] = []
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) {
      violations.push(message.text())
    }
  })
  const network = await page.context().newCDPSession(page)
  await network.send('Network.enable')
  const handshake = new Promise<number>((resolve) => {
    network.on('Network.webSocketHandshakeResponseReceived', ({ response }) =>
      resolve(response.status),
    )
  })

  await signIn(page, user)

  expect(await handshake).toBe(101)
  expect(violations).toEqual([])
})
