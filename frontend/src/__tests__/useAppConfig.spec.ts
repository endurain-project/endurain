import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { PublicServerSettings } from '@/features/config/types'

import { queryClient } from '@/plugins/vueQuery'
import { HttpError } from '@/services/http'
import { getRuntimeBackendHost, setRuntimeBackendHost } from '@/services/runtime'
import { fetchClientConfig } from '@/features/config/services/clientConfig'
import { queryKeys } from '@/services/queryKeys'
import {
  DEFAULT_PUBLIC_SERVER_SETTINGS,
  fetchPublicServerSettings,
} from '@/features/config/services/serverSettings'
import { loadAppConfig, useAppConfig } from '@/features/config/composables/useAppConfig'

vi.mock('@/features/config/services/serverSettings', async (importActual) => {
  const actual = await importActual<typeof import('@/features/config/services/serverSettings')>()
  return { ...actual, fetchPublicServerSettings: vi.fn<typeof actual.fetchPublicServerSettings>() }
})

vi.mock('@/features/config/services/clientConfig', () => ({
  fetchClientConfig: vi.fn<typeof fetchClientConfig>(),
}))

vi.mock('@/composables/useTelemetry', () => ({
  useTelemetry: () => ({ captureError: vi.fn<() => void>() }),
}))

const PUBLIC_ADDRESS = 'https://endurain.example.test'

beforeEach(() => {
  vi.mocked(fetchClientConfig).mockResolvedValue({ public_address: PUBLIC_ADDRESS })
  setRuntimeBackendHost(null)
})

describe('loadAppConfig server address', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    queryClient.clear()
  })

  it('asks the server for its address before it requests anything else', async () => {
    let hostWhenSettingsWereRequested: string | null = null
    vi.mocked(fetchPublicServerSettings).mockImplementationOnce(() => {
      hostWhenSettingsWereRequested = getRuntimeBackendHost()
      return Promise.resolve(DEFAULT_PUBLIC_SERVER_SETTINGS)
    })

    await loadAppConfig()

    expect(hostWhenSettingsWereRequested).toBe(PUBLIC_ADDRESS)
  })

  it('starts on the origin of the page when the server does not know the client configuration', async () => {
    vi.mocked(fetchClientConfig).mockRejectedValueOnce(new HttpError(404, 'Not Found'))
    vi.mocked(fetchPublicServerSettings).mockResolvedValueOnce(DEFAULT_PUBLIC_SERVER_SETTINGS)

    await loadAppConfig()

    expect(getRuntimeBackendHost()).toBeNull()
    expect(fetchPublicServerSettings).toHaveBeenCalledOnce()
    expect(useAppConfig().configError.value).toBe(false)
  })

  it('raises configError when the client configuration cannot be reached', async () => {
    vi.mocked(fetchClientConfig).mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await loadAppConfig()

    expect(useAppConfig().configError.value).toBe(true)
    expect(fetchPublicServerSettings).not.toHaveBeenCalled()
  })
})

describe('loadAppConfig configuration-error detection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    queryClient.clear()
  })

  it('raises configError when the backend host is unreachable (non-HTTP failure)', async () => {
    vi.mocked(fetchPublicServerSettings).mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await loadAppConfig()

    expect(useAppConfig().configError.value).toBe(true)
  })

  it('raises configError when the request times out', async () => {
    vi.mocked(fetchPublicServerSettings).mockRejectedValueOnce(
      new DOMException('The operation timed out.', 'TimeoutError'),
    )

    await loadAppConfig()

    expect(useAppConfig().configError.value).toBe(true)
  })

  it('stays quiet when the backend is reachable but answers with an HTTP error', async () => {
    vi.mocked(fetchPublicServerSettings).mockRejectedValueOnce(
      new HttpError(500, 'Internal Server Error'),
    )

    await loadAppConfig()

    expect(useAppConfig().configError.value).toBe(false)
  })

  it('clears a previous config error once the backend becomes reachable', async () => {
    vi.mocked(fetchPublicServerSettings).mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await loadAppConfig()
    expect(useAppConfig().configError.value).toBe(true)

    vi.mocked(fetchPublicServerSettings).mockResolvedValueOnce(DEFAULT_PUBLIC_SERVER_SETTINGS)
    await loadAppConfig()
    expect(useAppConfig().configError.value).toBe(false)
  })
})

describe('loadAppConfig settings cache', () => {
  const settings: PublicServerSettings = {
    ...DEFAULT_PUBLIC_SERVER_SETTINGS,
    signup_enabled: !DEFAULT_PUBLIC_SERVER_SETTINGS.signup_enabled,
    num_records_per_page: 50,
  }

  beforeEach(() => {
    vi.clearAllMocks()
    queryClient.clear()
  })

  it('derives the app config from the public server settings', async () => {
    vi.mocked(fetchPublicServerSettings).mockResolvedValueOnce(settings)

    await loadAppConfig()

    expect(fetchPublicServerSettings).toHaveBeenCalledOnce()
    expect(useAppConfig().config.value.features.signUp).toBe(settings.signup_enabled)
  })

  it('seeds the public settings query, so the first screen reads them without another request', async () => {
    vi.mocked(fetchPublicServerSettings).mockResolvedValueOnce(settings)

    await loadAppConfig()

    expect(queryClient.getQueryData(queryKeys.public.serverSettings())).toEqual(settings)
    expect(queryClient.getQueryState(queryKeys.public.serverSettings())?.isInvalidated).toBe(false)
  })

  it('caches nothing when the settings cannot be loaded, and leaves the config as it was', async () => {
    const before = useAppConfig().config.value
    vi.mocked(fetchPublicServerSettings).mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await loadAppConfig()

    expect(queryClient.getQueryData(queryKeys.public.serverSettings())).toBeUndefined()
    expect(useAppConfig().config.value).toBe(before)
  })
})
