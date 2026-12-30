import type {
  IdentityProvider,
  IdentityProviderCreateDto,
  IdentityProviderDto,
  IdentityProviderInput,
  IdentityProviderTemplate,
  IdentityProviderTemplateDto,
  IdentityProviderUpdateDto,
} from '@/features/identityProviders/types'
import type { StepUpInput } from '@/features/security/types'

import { apiFetch } from '@/services/http'
import { fetchAllPages } from '@/services/pagination'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'
import { toStepUpWire } from '@/features/security/services/security'

/** Problem type of a save refused because another provider already uses the issuer URL. */
export const IDP_ISSUER_IN_USE_TYPE = 'urn:endurain:error:issuer-in-use'

/** Problem type of a save refused because the issuer URL cannot change while users are linked. */
export const IDP_LOCKED_TYPE = 'urn:endurain:error:identity-provider-locked'

/**
 * Maps a raw `IdentityProvider` payload to the clean {@link IdentityProvider}
 * model — the single boundary where the backend wire format (snake_case) is
 * normalized so components never see the raw DTO.
 *
 * @param dto - Raw identity-provider payload from the backend.
 * @returns The normalized identity-provider model.
 */
export function mapIdentityProvider(dto: IdentityProviderDto): IdentityProvider {
  return {
    id: dto.id,
    version: rowVersion(dto.version),
    name: dto.name,
    slug: dto.slug,
    providerType: dto.provider_type,
    enabled: dto.enabled,
    issuerUrl: dto.issuer_url ?? null,
    clientId: dto.client_id ?? null,
    scopes: dto.scopes,
    icon: dto.icon ?? null,
    iconUploaded: dto.icon_uploaded ?? false,
    autoCreateUsers: dto.auto_create_users,
    linkByEmail: dto.link_by_email,
    syncUserInfo: dto.sync_user_info,
    syncEmail: dto.sync_email,
    authorizationEndpoint: dto.authorization_endpoint ?? null,
    tokenEndpoint: dto.token_endpoint ?? null,
    userinfoEndpoint: dto.userinfo_endpoint ?? null,
    hasLinkedUsers: dto.has_linked_users,
  }
}

/**
 * Maps a raw `IdentityProviderTemplate` payload to the clean model.
 *
 * @param dto - Raw preset payload from the backend.
 * @returns The normalized preset model.
 */
export function mapIdentityProviderTemplate(
  dto: IdentityProviderTemplateDto,
): IdentityProviderTemplate {
  return {
    templateId: dto.template_id,
    name: dto.name,
    providerType: dto.provider_type,
    issuerUrl: dto.issuer_url ?? null,
    linkByEmail: dto.link_by_email,
    syncEmail: dto.sync_email,
    scopes: dto.scopes,
    icon: dto.icon ?? null,
    description: dto.description,
    configurationNotes: dto.configuration_notes ?? null,
  }
}

/**
 * Projects a stored provider back onto the editable input shape, leaving the
 * client secret unset so it round-trips untouched. Used by the inline
 * enable/disable toggle, which re-sends the record with a flipped `enabled`.
 *
 * @param provider - The stored provider.
 * @returns The provider input with no client secret.
 */
export function toProviderInput(provider: IdentityProvider): IdentityProviderInput {
  return {
    name: provider.name,
    slug: provider.slug,
    providerType: provider.providerType,
    enabled: provider.enabled,
    issuerUrl: provider.issuerUrl,
    clientId: provider.clientId,
    clientSecret: null,
    scopes: provider.scopes,
    icon: provider.icon,
    autoCreateUsers: provider.autoCreateUsers,
    linkByEmail: provider.linkByEmail,
    syncUserInfo: provider.syncUserInfo,
    syncEmail: provider.syncEmail,
  }
}

/**
 * Builds the shared editable wire fields from a {@link IdentityProviderInput}.
 *
 * @param input - The clean provider input from the form.
 * @returns The snake-cased fields common to create and update; a missing client id is left out, because the
 * backend refuses an explicit null.
 */
function toWireBase(input: IdentityProviderInput) {
  return {
    name: input.name,
    slug: input.slug,
    provider_type: input.providerType,
    enabled: input.enabled,
    issuer_url: input.issuerUrl,
    ...(input.clientId === null ? {} : { client_id: input.clientId }),
    scopes: input.scopes,
    icon: input.icon,
    auto_create_users: input.autoCreateUsers,
    link_by_email: input.linkByEmail,
    sync_user_info: input.syncUserInfo,
    sync_email: input.syncEmail,
  }
}

/**
 * Fetches all configured identity providers (admin scope
 * `identity-providers:read`), including disabled ones.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The providers, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchIdentityProviders(signal?: AbortSignal): Promise<IdentityProvider[]> {
  const dtos = await fetchAllPages<IdentityProviderDto>('/identity-providers', undefined, {
    signal,
  })
  return dtos.map(mapIdentityProvider)
}

/**
 * Fetches the catalogue of provider presets (admin scope
 * `identity-providers:read`).
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The presets, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchIdentityProviderTemplates(
  signal?: AbortSignal,
): Promise<IdentityProviderTemplate[]> {
  const dtos = await apiFetch<IdentityProviderTemplateDto[] | null>(
    '/identity-providers/templates',
    { signal },
  )
  return (dtos ?? []).map(mapIdentityProviderTemplate)
}

/**
 * Creates an identity provider (admin scope `identity-providers:write`). The
 * client id and secret are required here; the backend returns `409` on a duplicate slug.
 * The request carries the administrator's own step-up.
 *
 * @param input - The clean provider input.
 * @param stepUp - The administrator's step-up credentials.
 * @returns The created provider, mapped to the clean model.
 * @throws {HttpError} When the request fails (e.g. duplicate slug).
 */
export async function createIdentityProvider(
  input: IdentityProviderInput,
  stepUp: StepUpInput,
): Promise<IdentityProvider> {
  const payload: IdentityProviderCreateDto = {
    ...toWireBase(input),
    client_id: input.clientId ?? '',
    client_secret: input.clientSecret ?? '',
    step_up: toStepUpWire(stepUp),
  }
  const dto = await apiFetch<IdentityProviderDto>('/identity-providers', {
    method: 'POST',
    body: JSON.stringify(payload),
    idempotent: true,
  })
  return mapIdentityProvider(dto)
}

/**
 * Updates an identity provider (admin scope `identity-providers:write`). The
 * client secret is sent only when the admin entered a new one, so leaving the
 * field blank keeps the stored secret. The request carries the administrator's own step-up.
 *
 * @param id - The provider id.
 * @param input - The clean provider input.
 * @param version - The provider version read by the editor.
 * @param stepUp - The administrator's step-up credentials.
 * @returns The updated provider, mapped to the clean model.
 * @throws {HttpError} When the request fails (e.g. duplicate slug, not found).
 */
export async function updateIdentityProvider(
  id: string,
  input: IdentityProviderInput,
  version: number,
  stepUp: StepUpInput,
): Promise<IdentityProvider> {
  const payload: IdentityProviderUpdateDto = {
    ...toWireBase(input),
    step_up: toStepUpWire(stepUp),
  }
  if (input.clientSecret) {
    payload.client_secret = input.clientSecret
  }
  const dto = await apiFetch<IdentityProviderDto>(`/identity-providers/${id}`, {
    method: 'PATCH',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapIdentityProvider(dto)
}

/**
 * Deletes an identity provider (admin scope `identity-providers:write`). The
 * backend returns `409` when users are still linked to the provider. The request
 * carries the administrator's own step-up.
 *
 * @param id - The provider id.
 * @param version - The provider version the list item was read at, for `If-Match`.
 * @param stepUp - The administrator's step-up credentials.
 * @throws {HttpError} When the request fails (e.g. users still linked, `403` when the step-up is refused, or `412` when stale).
 */
export async function deleteIdentityProvider(
  id: string,
  version: number,
  stepUp: StepUpInput,
): Promise<void> {
  await apiFetch(`/identity-providers/${id}/delete`, {
    method: 'POST',
    headers: ifMatchHeaders(version),
    body: JSON.stringify({ step_up: toStepUpWire(stepUp) }),
    responseType: 'void',
  })
}

/**
 * Uploads the image a provider shows on the login screen (admin scope
 * `identity-providers:write`). The file is sent as multipart form data under the
 * `file` field; the backend validates it and stores it under a server-generated
 * key, so the caller's filename is never used. The upload replaces any custom
 * icon URL until it is removed.
 *
 * @param id - The provider id.
 * @param file - The PNG, JPEG or WebP image.
 * @throws {HttpError} When the upload fails (e.g. wrong file type or too large).
 */
export async function uploadIdentityProviderIcon(id: string, file: File): Promise<void> {
  const formData = new FormData()
  formData.append('file', file)
  await apiFetch(`/identity-providers/${id}/icon`, {
    method: 'PUT',
    body: formData,
    responseType: 'void',
    timeoutMs: 0,
  })
}

/**
 * Removes a provider's uploaded icon (admin scope `identity-providers:write`).
 *
 * @param id - The provider id.
 * @throws {HttpError} When the deletion fails.
 */
export async function deleteIdentityProviderIcon(id: string): Promise<void> {
  await apiFetch(`/identity-providers/${id}/icon`, {
    method: 'DELETE',
    responseType: 'void',
  })
}
