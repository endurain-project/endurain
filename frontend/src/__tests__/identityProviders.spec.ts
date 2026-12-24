import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  IdentityProviderDto,
  IdentityProviderInput,
  IdentityProviderTemplateDto,
} from '@/features/identityProviders/types'

import { apiFetch } from '@/services/http'
import {
  createIdentityProvider,
  deleteIdentityProvider,
  deleteIdentityProviderIcon,
  fetchIdentityProviders,
  fetchIdentityProviderTemplates,
  mapIdentityProvider,
  mapIdentityProviderTemplate,
  toProviderInput,
  updateIdentityProvider,
  uploadIdentityProviderIcon,
} from '@/features/identityProviders/services/identityProviders'
import {
  isBuiltinProviderIcon,
  resolveProviderLogo,
} from '@/features/identityProviders/utils/providerIcon'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** Builds a full `IdentityProvider` wire payload, overridable per case. */
function makeProviderDto(overrides: Partial<IdentityProviderDto> = {}): IdentityProviderDto {
  return {
    id: '00000000-0000-4000-8000-000000000003',
    version: 1,
    name: 'Keycloak',
    slug: 'keycloak',
    provider_type: 'oidc',
    enabled: true,
    issuer_url: 'https://idp.test/realms/main',
    authorization_endpoint: 'https://idp.test/auth',
    token_endpoint: 'https://idp.test/token',
    userinfo_endpoint: 'https://idp.test/userinfo',
    scopes: 'openid profile email',
    icon: 'keycloak',
    icon_uploaded: false,
    auto_create_users: true,
    link_by_email: false,
    sync_user_info: true,
    sync_email: false,
    client_id: 'endurain',
    has_linked_users: false,
    user_mapping: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...overrides,
  }
}

/** Builds a full `IdentityProviderTemplateRead` wire payload, overridable per case. */
function makeTemplateDto(
  overrides: Partial<IdentityProviderTemplateDto> = {},
): IdentityProviderTemplateDto {
  return {
    template_id: 'keycloak',
    name: 'Keycloak',
    provider_type: 'oidc',
    issuer_url: 'https://idp.test',
    link_by_email: false,
    sync_email: false,
    scopes: 'openid profile email',
    icon: 'keycloak',
    user_mapping: null,
    description: 'Keycloak OIDC',
    configuration_notes: 'Create a confidential client',
    ...overrides,
  }
}

/** The administrator's step-up sent with every create and edit. */
const stepUp = { currentPassword: 'admin-pw', mfaCode: null }

/** A clean provider input used by the create/update cases. */
function makeInput(overrides: Partial<IdentityProviderInput> = {}): IdentityProviderInput {
  return {
    name: 'Keycloak',
    slug: 'keycloak',
    providerType: 'oidc',
    enabled: true,
    issuerUrl: 'https://idp.test',
    clientId: 'endurain',
    clientSecret: 'shh',
    scopes: 'openid profile email',
    icon: 'keycloak',
    autoCreateUsers: true,
    linkByEmail: false,
    syncUserInfo: true,
    syncEmail: false,
    ...overrides,
  }
}

describe('mapIdentityProvider', () => {
  it('maps the wire shape to the clean camel-cased model', () => {
    expect(mapIdentityProvider(makeProviderDto())).toEqual({
      id: '00000000-0000-4000-8000-000000000003',
      version: 1,
      name: 'Keycloak',
      slug: 'keycloak',
      providerType: 'oidc',
      enabled: true,
      issuerUrl: 'https://idp.test/realms/main',
      clientId: 'endurain',
      scopes: 'openid profile email',
      icon: 'keycloak',
      iconUploaded: false,
      autoCreateUsers: true,
      linkByEmail: false,
      syncUserInfo: true,
      syncEmail: false,
      authorizationEndpoint: 'https://idp.test/auth',
      tokenEndpoint: 'https://idp.test/token',
      userinfoEndpoint: 'https://idp.test/userinfo',
      hasLinkedUsers: false,
    })
  })

  it('maps whether users are linked', () => {
    expect(mapIdentityProvider(makeProviderDto({ has_linked_users: true })).hasLinkedUsers).toBe(
      true,
    )
  })

  it('maps the link-by-email and email-sync switches', () => {
    expect(
      mapIdentityProvider(makeProviderDto({ link_by_email: true, sync_email: true })),
    ).toMatchObject({ linkByEmail: true, syncEmail: true })
  })

  it('maps an oauth2 provider type', () => {
    expect(mapIdentityProvider(makeProviderDto({ provider_type: 'oauth2' })).providerType).toBe(
      'oauth2',
    )
  })

  it('normalizes absent optional fields to null', () => {
    const provider = mapIdentityProvider(
      makeProviderDto({ issuer_url: null, client_id: null, icon: null }),
    )
    expect(provider.issuerUrl).toBeNull()
    expect(provider.clientId).toBeNull()
    expect(provider.icon).toBeNull()
  })
})

describe('mapIdentityProviderTemplate', () => {
  it('maps the wire shape to the clean model', () => {
    expect(mapIdentityProviderTemplate(makeTemplateDto())).toEqual({
      templateId: 'keycloak',
      name: 'Keycloak',
      providerType: 'oidc',
      issuerUrl: 'https://idp.test',
      linkByEmail: false,
      syncEmail: false,
      scopes: 'openid profile email',
      icon: 'keycloak',
      description: 'Keycloak OIDC',
      configurationNotes: 'Create a confidential client',
    })
  })
})

describe('toProviderInput', () => {
  it('projects a stored provider to an input with no client secret', () => {
    const input = toProviderInput(mapIdentityProvider(makeProviderDto()))
    expect(input.clientSecret).toBeNull()
    expect(input).toMatchObject({ name: 'Keycloak', slug: 'keycloak', enabled: true })
  })

  it('keeps the two switches of the stored provider', () => {
    const input = toProviderInput(
      mapIdentityProvider(makeProviderDto({ link_by_email: true, sync_email: true })),
    )
    expect(input).toMatchObject({ linkByEmail: true, syncEmail: true })
  })
})

describe('identity providers service requests', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('fetchIdentityProviders reads every page and maps the providers', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce({ items: [makeProviderDto()], next: 2 })
      .mockResolvedValueOnce({
        items: [makeProviderDto({ id: '00000000-0000-4000-8000-000000000004' })],
        next: null,
      })

    expect((await fetchIdentityProviders()).map((provider) => provider.id)).toEqual([
      '00000000-0000-4000-8000-000000000003',
      '00000000-0000-4000-8000-000000000004',
    ])
    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      '/identity-providers?num_records=200&page_number=1',
      {
        signal: undefined,
      },
    )
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      '/identity-providers?num_records=200&page_number=2',
      {
        signal: undefined,
      },
    )
  })

  it('fetchIdentityProviderTemplates reads the templates endpoint', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce([makeTemplateDto()])
    expect(await fetchIdentityProviderTemplates()).toHaveLength(1)
    expect(apiFetch).toHaveBeenCalledWith('/identity-providers/templates', { signal: undefined })
  })

  it('createIdentityProvider posts the wire body including the client secret', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(makeProviderDto())
    })

    await createIdentityProvider(makeInput(), stepUp)

    expect(apiFetch).toHaveBeenCalledWith(
      '/identity-providers',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(JSON.parse(body as string)).toEqual({
      name: 'Keycloak',
      slug: 'keycloak',
      provider_type: 'oidc',
      enabled: true,
      issuer_url: 'https://idp.test',
      client_id: 'endurain',
      scopes: 'openid profile email',
      icon: 'keycloak',
      auto_create_users: true,
      link_by_email: false,
      sync_user_info: true,
      sync_email: false,
      client_secret: 'shh',
      step_up: { current_password: 'admin-pw', mfa_code: null },
    })
  })

  it('createIdentityProvider sends the two switches as the form set them', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(makeProviderDto())
    })

    await createIdentityProvider(
      makeInput({ providerType: 'oauth2', linkByEmail: true, syncEmail: true }),
      stepUp,
    )

    expect(JSON.parse(body as string)).toMatchObject({
      provider_type: 'oauth2',
      link_by_email: true,
      sync_email: true,
    })
  })

  it('updateIdentityProvider omits the client secret when not provided', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(makeProviderDto())
    })

    await updateIdentityProvider(
      '00000000-0000-4000-8000-000000000003',
      makeInput({ clientSecret: null }),
      4,
      stepUp,
    )

    expect(apiFetch).toHaveBeenCalledWith(
      '/identity-providers/00000000-0000-4000-8000-000000000003',
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"4"' } }),
    )
    const parsed = JSON.parse(body as string) as Record<string, unknown>
    expect(parsed).not.toHaveProperty('client_secret')
    expect(parsed).toMatchObject({
      name: 'Keycloak',
      enabled: true,
      step_up: { current_password: 'admin-pw', mfa_code: null },
    })
  })

  it('updateIdentityProvider leaves out a null client id, which the backend refuses', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(makeProviderDto())
    })

    await updateIdentityProvider(
      '00000000-0000-4000-8000-000000000003',
      makeInput({ clientId: null, clientSecret: null }),
      4,
      stepUp,
    )

    expect(JSON.parse(body as string) as Record<string, unknown>).not.toHaveProperty('client_id')
  })

  it('updateIdentityProvider includes the client secret when provided', async () => {
    let body: unknown
    vi.mocked(apiFetch).mockImplementation((_path, init) => {
      body = init?.body
      return Promise.resolve(makeProviderDto())
    })

    await updateIdentityProvider(
      '00000000-0000-4000-8000-000000000003',
      makeInput({ clientSecret: 'rotated' }),
      4,
      stepUp,
    )

    expect((JSON.parse(body as string) as Record<string, unknown>).client_secret).toBe('rotated')
  })

  it('deleteIdentityProvider POSTs the step-up to the delete route', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteIdentityProvider('00000000-0000-4000-8000-000000000003', 5, stepUp)

    expect(apiFetch).toHaveBeenCalledWith(
      '/identity-providers/00000000-0000-4000-8000-000000000003/delete',
      {
        method: 'POST',
        headers: { 'If-Match': '"5"' },
        body: JSON.stringify({ step_up: { current_password: 'admin-pw', mfa_code: null } }),
        responseType: 'void',
      },
    )
  })

  it('uploadIdentityProviderIcon posts the file as multipart form data', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)
    const file = new File(['png'], 'logo.png', { type: 'image/png' })

    await uploadIdentityProviderIcon('00000000-0000-4000-8000-000000000003', file)

    const [path, init] = vi.mocked(apiFetch).mock.calls[0] ?? ['', {}]
    expect(path).toBe('/identity-providers/00000000-0000-4000-8000-000000000003/icon')
    expect(init).toMatchObject({ method: 'PUT', responseType: 'void', timeoutMs: 0 })
    expect((init as { body: FormData }).body.get('file')).toBe(file)
  })

  it('deleteIdentityProviderIcon issues a DELETE', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteIdentityProviderIcon('00000000-0000-4000-8000-000000000003')

    expect(apiFetch).toHaveBeenCalledWith(
      '/identity-providers/00000000-0000-4000-8000-000000000003/icon',
      {
        method: 'DELETE',
        responseType: 'void',
      },
    )
  })
})

describe('resolveProviderLogo', () => {
  it('returns a bundled asset for a built-in icon key', () => {
    const logo = resolveProviderLogo('keycloak')
    expect(logo).toBeTruthy()
    expect(typeof logo).toBe('string')
  })

  it('returns null for an icon that is not a built-in key', () => {
    expect(resolveProviderLogo('https://example.com/logo.png')).toBeNull()
  })

  it('returns null when no icon is set', () => {
    expect(resolveProviderLogo(null)).toBeNull()
    expect(resolveProviderLogo('')).toBeNull()
  })

  it('addresses an uploaded icon by the provider slug, ahead of the stored icon', () => {
    const logo = resolveProviderLogo('keycloak', { slug: 'my idp', iconUploaded: true })

    expect(logo?.endsWith('/public/idp/my%20idp/icon')).toBe(true)
  })

  it('adds the provider version to an uploaded icon so a replaced image is refetched', () => {
    const logo = resolveProviderLogo(null, { slug: 'x', iconUploaded: true, version: 4 })

    expect(logo?.endsWith('/public/idp/x/icon?v=4')).toBe(true)
  })

  it('ignores the slug when no icon is uploaded', () => {
    expect(resolveProviderLogo('keycloak', { slug: 'x', iconUploaded: false })).toBe(
      resolveProviderLogo('keycloak'),
    )
  })
})

describe('isBuiltinProviderIcon', () => {
  it('recognizes the built-in keys only', () => {
    expect(isBuiltinProviderIcon('keycloak')).toBe(true)
    expect(isBuiltinProviderIcon('custom')).toBe(false)
    expect(isBuiltinProviderIcon(null)).toBe(false)
  })
})
