import type { ClientConfig } from '@/features/config/types'

import { apiFetch } from '@/services/http'

/**
 * Fetches the deployment configuration the server gives the web app at boot.
 *
 * @returns The address of the server.
 * @throws {HttpError} When the server answers with an error, or with something other than JSON.
 */
export function fetchClientConfig(): Promise<ClientConfig> {
  return apiFetch<ClientConfig>('/public/client-config', {
    auth: false,
    retryOnUnauthorized: false,
  })
}
