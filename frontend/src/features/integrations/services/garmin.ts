import type {
  ActivityRefreshJob,
  DateRange,
  GarminApiKeyLinkDto,
  GarminApiKeyLinkInput,
  GarminSyncStatus,
  HealthSyncStatus,
  GarminLinkStatus,
  GarminLoginDto,
  GarminLoginInput,
  GarminMfaDto,
} from '@/features/integrations/types'

import type { StepUpInput, StepUpRequestDto } from '@/features/security/types'

import { apiFetch } from '@/services/http'
import { toStepUpWire } from '@/features/security/services/security'

/**
 * Starts linking a Garmin Connect account. The login runs in the background, so this
 * returns at once; follow the returned job with `useGarminLinkQuery`. When the account has MFA
 * the job turns `mfa_required` and the code goes through {@link submitGarminMfa}.
 *
 * @param input - The Garmin Connect username and password.
 * @returns The queued link job.
 * @throws {HttpError} When the request fails, including 409 while another link is running.
 */
export async function linkGarmin(input: GarminLoginInput): Promise<GarminLinkStatus> {
  const payload: GarminLoginDto = {
    username: input.username,
    password: input.password,
    // Garmin China (connect.garmin.cn) accounts authenticate against a separate
    // region; the dialog's toggle drives this flag.
    is_cn: input.isCn,
    step_up: toStepUpWire(input.stepUp),
  }
  return apiFetch<GarminLinkStatus>('/garmin/link', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

/**
 * Starts linking a Garmin Connect account with a personal API key. The key is verified in the
 * background, so this returns at once; follow the returned job with `useGarminLinkQuery`. A key
 * never asks for an MFA code.
 *
 * @param input - The personal API key, whether the account is a Garmin China one, and the step-up.
 * @returns The queued link job.
 * @throws {HttpError} When the request fails, including 409 while another link is running.
 */
export async function linkGarminApiKey(input: GarminApiKeyLinkInput): Promise<GarminLinkStatus> {
  const payload: GarminApiKeyLinkDto = {
    api_key: input.apiKey,
    is_cn: input.isCn,
    step_up: toStepUpWire(input.stepUp),
  }
  return apiFetch<GarminLinkStatus>('/garmin/link/api-key', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

/**
 * Submits the Garmin Connect MFA code the link attempt asked for.
 *
 * @param code - The MFA code from the user's authenticator/SMS.
 * @throws {HttpError} When the request fails.
 */
export async function submitGarminMfa(code: string): Promise<void> {
  const payload: GarminMfaDto = { mfa_code: code }
  await apiFetch('/garmin/mfa', {
    method: 'POST',
    body: JSON.stringify(payload),
    responseType: 'void',
  })
}

/**
 * Kicks off a background import of Garmin Connect activities in the given window.
 *
 * @param range - The inclusive date window to import.
 * @returns The queued sync job.
 * @throws {HttpError} When the request fails.
 */
export async function retrieveGarminActivities(range: DateRange): Promise<ActivityRefreshJob> {
  return apiFetch<ActivityRefreshJob>(
    `/garmin/activities?start_date=${encodeURIComponent(range.startDate)}&end_date=${encodeURIComponent(range.endDate)}`,
    { method: 'POST' },
  )
}

/**
 * Kicks off a background import of the user's Garmin Connect gear.
 *
 * @returns The queued sync job.
 * @throws {HttpError} When the request fails, including 409 while a gear sync is running.
 */
export async function retrieveGarminGear(): Promise<GarminSyncStatus> {
  return apiFetch<GarminSyncStatus>('/garmin/gear', { method: 'POST' })
}

/**
 * Kicks off a background import of Garmin Connect health data in the given window.
 *
 * @param range - The inclusive date window to import.
 * @returns The queued sync job.
 * @throws {HttpError} When the request fails, including 409 while a health sync is running.
 */
export async function retrieveGarminHealth(range: DateRange): Promise<HealthSyncStatus> {
  return apiFetch<HealthSyncStatus>(
    `/garmin/health?start_date=${encodeURIComponent(range.startDate)}&end_date=${encodeURIComponent(range.endDate)}`,
    { method: 'POST' },
  )
}

/**
 * Disconnects the user's Garmin Connect account (step-up gated).
 *
 * @param stepUp - The step-up credentials.
 * @throws {HttpError} When the request fails (403 step-up).
 */
export async function unlinkGarmin(stepUp: StepUpInput): Promise<void> {
  await apiFetch('/garmin/unlink', {
    method: 'POST',
    body: JSON.stringify({ step_up: toStepUpWire(stepUp) } satisfies StepUpRequestDto),
    responseType: 'void',
  })
}
