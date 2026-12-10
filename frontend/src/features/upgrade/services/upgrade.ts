import type { UpgradeStatus } from '@/features/upgrade/types'

import { apiFetch } from '@/services/http'

/**
 * Fetches how far the server's upgrade of its stored data is. The route answers while every other one is refused.
 *
 * @returns The step the upgrade is at and what it has left, or nothing in progress once it is done.
 * @throws {HttpError} When the endpoint cannot be reached.
 */
export async function fetchUpgradeStatus(): Promise<UpgradeStatus> {
  return apiFetch<UpgradeStatus>('/public/upgrade', { auth: false, retryOnUnauthorized: false })
}
