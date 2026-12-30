import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import type { Activity, ActivityDto, ActivityUpload } from '@/features/activities/types'
import type { Schemas } from '@/types'

import i18n from '@/i18n'
import ActivityDetailHeader from '@/features/activities/components/ActivityDetailHeader.vue'
import { mapActivityUpload } from '@/features/activities/services/activities'
import { clientAppLabel } from '@/utils/clientApp'

import { makeActivity, userUuid } from './fixtures/activity'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

type SourceDto = Schemas['ActivitySourceRead']

/** Builds the wire payload of a source an app uploaded. */
function makeSource(overrides: Partial<SourceDto> = {}): SourceDto {
  return {
    kind: 'file',
    channel: 'upload',
    received_at: '2026-06-01T10:00:00Z',
    is_primary: true,
    app_id: 'org.example.app',
    app_name: 'Example',
    ...overrides,
  }
}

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
    'nodomain.freeyourgadget.gadgetbridge.some-later-build',
  ])('names the Gadgetbridge build %s', (appId) => {
    expect(clientAppLabel({ appId, appName: null })).toBe('Gadgetbridge')
  })
})

describe('mapActivityUpload', () => {
  const upload = (sources: ActivityDto['sources']) => mapActivityUpload(sources ?? [])

  it('reads the app and the origin of the source the data comes from', () => {
    const other = makeSource({ is_primary: false, app_id: 'org.example.other' })
    const primary = makeSource({ origin_app: 'com.example.watch', origin_name: 'Watch' })

    expect(upload([other, primary])).toEqual({
      app: { appId: 'org.example.app', appName: 'Example' },
      origin: 'Watch (com.example.watch)',
    })
  })

  it('has no origin for a file the app did not relay', () => {
    expect(upload([makeSource()])?.origin).toBeNull()
  })

  it('names an origin without a name by its id', () => {
    expect(upload([makeSource({ origin_app: 'com.example.watch' })])?.origin).toBe(
      'com.example.watch',
    )
  })

  it.each([
    ['a provider sync', [makeSource({ channel: 'strava_sync' })]],
    ['an entry by hand', [makeSource({ kind: 'manual', channel: 'manual' })]],
    ['a source of unknown channel', [makeSource({ channel: null })]],
    ['anyone but the owner, who reads no sources', []],
  ])('is null for %s', (_case, sources) => {
    expect(upload(sources)).toBeNull()
  })
})

describe('the app line of an activity', () => {
  function headerText(upload: ActivityUpload | null): string {
    const activity: Activity = makeActivity({ upload })
    return mount(ActivityDetailHeader, {
      props: { activity, units: 'metric', currentUserId: userUuid(7) },
      global: {
        plugins: [i18n],
        stubs: { ActivityActionsMenu: true, SafeHtml: true, UserAvatar: true },
      },
    }).text()
  }
  const app = { appId: 'com.endurain.endurain', appName: null }

  it('names the app', () => {
    expect(headerText({ app, origin: null })).toContain('Uploaded with Endurain Mobile')
  })

  it('names the app that recorded it and the one that relayed it', () => {
    expect(headerText({ app, origin: 'Samsung Health' })).toContain(
      'Samsung Health via Endurain Mobile',
    )
  })

  it('names the app that recorded it when the one that relayed it is not known', () => {
    const relayed = { app: { appId: null, appName: null }, origin: 'Samsung Health' }

    expect(headerText(relayed)).toContain('Recorded with Samsung Health')
  })

  it('shows nothing when neither app is known', () => {
    const unknown = { app: { appId: null, appName: null }, origin: null }

    expect(headerText(unknown)).not.toMatch(/Uploaded with|Recorded with|via/)
    expect(headerText(null)).not.toMatch(/Uploaded with|Recorded with|via/)
  })
})
