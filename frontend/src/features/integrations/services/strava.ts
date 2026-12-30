import type {
  ActivityRefreshJob,
  DateRange,
  StravaClientDto,
  StravaClientInput,
  StravaLinkDto,
  StravaStateDto,
  StravaSyncStatus,
} from '@/features/integrations/types'

import type { StepUpInput, StepUpRequestDto } from '@/features/security/types'

import { followJob, JobTimeoutError, rateLimitedUntil } from '@/services/jobStatus'
import { apiFetch } from '@/services/http'
import { getRuntimeBackendHost } from '@/services/runtime'
import { toStepUpWire } from '@/features/security/services/security'

/** The OAuth scopes Endurain requests from Strava (read-only access). */
const STRAVA_SCOPE = 'read,profile:read_all,activity:read_all'

/** The problem type the server answers a link with when Strava granted fewer scopes than requested. */
export const STRAVA_SCOPE_INSUFFICIENT_TYPE = 'urn:endurain:error:provider-scope-insufficient'

/** How often the status of a queued Strava link or unlink is read. */
const STRAVA_SYNC_POLL_MS = 1_000

/** How long to follow a queued Strava link or unlink before giving up on it. */
const STRAVA_SYNC_TIMEOUT_MS = 120_000

/**
 * Follows a queued Strava job (link or unlink) until it finishes or waits for Strava's rate limit.
 *
 * @param queued - The 202 body of the request that queued the job.
 * @param label - The job's name, for the error message.
 * @returns The finished or waiting job.
 * @throws {Error} When the job fails on the server or does not finish in time.
 */
async function followStravaSync(
  queued: StravaSyncStatus,
  label: string,
): Promise<StravaSyncStatus> {
  let job: StravaSyncStatus
  try {
    job = await followJob<StravaSyncStatus['kind']>(queued.id, {
      intervalMs: STRAVA_SYNC_POLL_MS,
      timeoutMs: STRAVA_SYNC_TIMEOUT_MS,
      until: (read) => rateLimitedUntil(read) !== null,
    })
  } catch (error) {
    throw error instanceof JobTimeoutError
      ? new Error(`${label} Strava did not finish in time`)
      : error
  }
  if (job.status === 'failed') {
    throw new Error(`${label} Strava failed`)
  }
  return job
}

/**
 * Asks the server for a one-time CSRF `state` that correlates the OAuth callback back to this
 * account, handing it the Strava application to link through (step-up gated). The server keeps
 * both briefly and stores the application only when the link completes, together with its tokens.
 *
 * @param input - The Strava application's client id and secret.
 * @param stepUp - The step-up credentials.
 * @returns The opaque state to send to Strava.
 * @throws {HttpError} When the request fails, including 403 step-up.
 */
export async function beginStravaState(
  input: StravaClientInput,
  stepUp: StepUpInput,
): Promise<string> {
  const payload: StravaClientDto = {
    client_id: input.clientId,
    client_secret: input.clientSecret,
    step_up: toStepUpWire(stepUp),
  }
  const { state } = await apiFetch<StravaStateDto>('/strava/state', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return state
}

/**
 * Builds the Strava OAuth authorization URL the browser is sent to (full-page).
 * Strava redirects back to `{host}/strava/callback` with `code` + `state`.
 *
 * @param state - The CSRF state previously stored via {@link beginStravaState}.
 * @param clientId - The Strava application's client id.
 * @returns The absolute Strava authorize URL.
 */
export function buildStravaAuthUrl(state: string, clientId: number): string {
  const host = getRuntimeBackendHost() ?? window.location.origin
  const redirectUri = encodeURIComponent(`${host}/strava/callback`)
  return (
    `https://www.strava.com/oauth/authorize?client_id=${clientId}` +
    `&response_type=code&redirect_uri=${redirectUri}&approval_prompt=force` +
    `&scope=${STRAVA_SCOPE}&state=${encodeURIComponent(state)}`
  )
}

/**
 * Completes the Strava link by exchanging the OAuth `code` for tokens. Called
 * from the `/strava/callback` view after Strava redirects back. The server queues the
 * exchange, so this follows the queued job until it finishes.
 *
 * @param state - The state echoed back by Strava.
 * @param code - The authorization code from Strava.
 * @param scope - The comma-separated scopes Strava reports as granted.
 * @throws {HttpError} When the request is refused (e.g. an invalid state, a link already running, or
 *   a grant missing a required scope, which has type {@link STRAVA_SCOPE_INSUFFICIENT_TYPE}).
 * @throws {Error} When the exchange fails on the server or does not finish in time.
 */
export async function completeStravaLink(
  state: string,
  code: string,
  scope: string,
): Promise<void> {
  const payload: StravaLinkDto = { state, code, scope }
  const queued = await apiFetch<StravaSyncStatus>('/strava/link', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  await followStravaSync(queued, 'Linking')
}

/**
 * Kicks off a background import of Strava activities in the given date window.
 *
 * @param range - The inclusive date window to import.
 * @returns The queued sync job.
 * @throws {HttpError} When the request fails.
 */
export async function retrieveStravaActivities(range: DateRange): Promise<ActivityRefreshJob> {
  return apiFetch<ActivityRefreshJob>(
    `/strava/activities?start_date=${encodeURIComponent(range.startDate)}&end_date=${encodeURIComponent(range.endDate)}`,
    { method: 'POST' },
  )
}

/**
 * Kicks off a background import of the user's Strava gear.
 *
 * @returns The queued sync job.
 * @throws {HttpError} When the request fails, including 409 while a gear sync is running.
 */
export async function retrieveStravaGear(): Promise<StravaSyncStatus> {
  return apiFetch<StravaSyncStatus>('/strava/gear', { method: 'POST' })
}

/**
 * Disconnects the user's Strava account. The server queues the unlink, because it revokes the
 * authorization with Strava and deletes what was imported from it, so this follows the queued
 * job until it finishes or waits for Strava's rate limit. Step-up gated.
 *
 * @param stepUp - The step-up credentials.
 * @returns When the unlink continues, when Strava's rate limit made it wait, or `null` once it finished.
 * @throws {HttpError} When the request fails (403 step-up).
 * @throws {Error} When the unlink fails on the server or does not finish in time.
 */
export async function unlinkStrava(stepUp: StepUpInput): Promise<string | null> {
  const queued = await apiFetch<StravaSyncStatus>('/strava/unlink', {
    method: 'POST',
    body: JSON.stringify({ step_up: toStepUpWire(stepUp) } satisfies StepUpRequestDto),
  })
  return rateLimitedUntil(await followStravaSync(queued, 'Unlinking'))
}
