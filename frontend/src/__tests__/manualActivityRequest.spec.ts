import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { HttpError } from '@/services/http'
import { createManualActivity } from '@/features/activities/services/activities'
import { isProblem } from '@/services/problems'

import { activityUuid } from './fixtures/activity'

vi.mock('@/services/runtime', () => ({
  getApiBaseUrl: () => '',
  getRuntimeBackendHost: () => null,
  getBackendAssetUrl: (path: string) => path,
}))

vi.mock('@/services/authTokens', () => ({
  getAccessToken: vi.fn<() => string | null>(() => 'access-token'),
  setAuthTokens: vi.fn<() => void>(),
  clearAuthTokens: vi.fn<() => void>(),
}))

const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>()

beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  fetchMock.mockReset()
  vi.unstubAllGlobals()
})

const entry = {
  name: 'Pool swim',
  activityType: 'lap_swimming',
  startTime: '2026-06-01T07:30:00+01:00',
  timezone: 'Europe/Lisbon',
  durationSeconds: 2700,
  distance: 1500,
  elevationGain: null,
  calories: null,
  workoutRpe: null,
  workoutFeeling: null,
  description: '',
  privateNotes: '',
  visibility: null,
  gearIds: null,
} as const

describe('creating an activity by hand over HTTP', () => {
  it('sends one quoted Idempotency-Key with the POST', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: activityUuid(9),
          version: 1,
          name: 'Pool swim',
          activity_type: 'lap_swimming',
          distance: 1500,
          is_hidden: false,
        }),
        { status: 201, headers: { 'Content-Type': 'application/json' } },
      ),
    )

    await createManualActivity(entry)

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/activities')
    expect(init.method).toBe('POST')
    expect(new Headers(init.headers).get('Idempotency-Key')).toMatch(/^"[0-9a-f-]{36}"$/)
  })

  it('reads the overlapping activity out of a same-effort refusal', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          type: 'urn:endurain:error:same-effort-exists',
          detail: 'Same effort',
          activity_id: activityUuid(4),
        }),
        { status: 409, headers: { 'Content-Type': 'application/problem+json' } },
      ),
    )

    const error = await createManualActivity(entry).catch((caught: unknown) => caught)

    expect(error).toBeInstanceOf(HttpError)
    expect(isProblem(error, 'same-effort-exists')).toBe(true)
    expect((error as HttpError).activityId).toBe(activityUuid(4))
  })
})
