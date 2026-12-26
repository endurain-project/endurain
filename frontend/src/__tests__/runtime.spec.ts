import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  getApiBaseUrl,
  getBackendAssetUrl,
  getRuntimeBackendHost,
  getWebSocketUrl,
  setRuntimeBackendHost,
} from '@/services/runtime'

describe('runtime backend configuration', () => {
  beforeEach(() => {
    setRuntimeBackendHost(null)
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('uses the address the server reported for API and websocket calls', () => {
    setRuntimeBackendHost('https://endurain.example.test/')

    expect(getApiBaseUrl()).toBe('https://endurain.example.test/api/v1')
    expect(getWebSocketUrl()).toBe('wss://endurain.example.test/api/v1/ws')
  })

  it('uses the address the server reported for backend assets', () => {
    setRuntimeBackendHost('https://endurain.example.test')

    expect(getBackendAssetUrl('/server_images/login.png')).toBe(
      'https://endurain.example.test/server_images/login.png',
    )
  })

  it('returns an already-absolute asset URL unchanged', () => {
    // Object storage hands back presigned absolute URLs; prefixing the backend
    // host would corrupt them.
    setRuntimeBackendHost('https://endurain.example.test')

    expect(getBackendAssetUrl('https://cdn.test/activity_media/5_a.jpg?sig=x')).toBe(
      'https://cdn.test/activity_media/5_a.jpg?sig=x',
    )
  })

  it('uses the origin of the page until the server reported an address', () => {
    expect(getRuntimeBackendHost()).toBeNull()
    expect(getApiBaseUrl()).toBe('/api/v1')
    expect(getBackendAssetUrl('/server_images/login.png')).toBe('/server_images/login.png')
  })

  it('uses VITE_API_URL until the server reported an address', () => {
    vi.stubEnv('VITE_API_URL', 'http://localhost:8080/api/v1/')
    expect(getApiBaseUrl()).toBe('http://localhost:8080/api/v1')

    setRuntimeBackendHost('https://endurain.example.test')
    expect(getApiBaseUrl()).toBe('https://endurain.example.test/api/v1')
  })
})
