import { describe, expect, it } from 'vitest'

import { clientAppLabel } from '@/utils/clientApp'

describe('clientAppLabel', () => {
  it.each([
    ['a known app by our name for it', 'com.endurain.endurain', 'Anything', 'Endurain Mobile'],
    ['an unknown app with its id beside its name', 'org.x.app', 'Mine', 'Mine (org.x.app)'],
    [
      'an app that borrows a known name',
      'org.evil.app',
      'Endurain Web',
      'Endurain Web (org.evil.app)',
    ],
    ['an app without a name by its id', 'org.x.app', null, 'org.x.app'],
    ['an API key by its name', null, 'My script', 'My script'],
    ['nothing when nothing is known', null, null, null],
  ])('names %s', (_case, appId, appName, expected) => {
    expect(clientAppLabel({ appId, appName })).toBe(expected)
  })

  it.each([
    'nodomain.freeyourgadget.gadgetbridge',
    'nodomain.freeyourgadget.gadgetbridge.nightly',
    'nodomain.freeyourgadget.gadgetbridge.nightly-nopebble',
    'com.espruino.gadgetbridge.banglejs',
    'com.espruino.gadgetbridge.banglejs.nightly',
    'com.espruino.gadgetbridge.banglejs.nightly-nopebble',
  ])('names the Gadgetbridge build %s', (appId) => {
    expect(clientAppLabel({ appId, appName: null })).toBe('Gadgetbridge')
  })
})
