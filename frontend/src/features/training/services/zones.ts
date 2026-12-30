import type {
  EffectiveZones,
  EffectiveZonesByKind,
  EffectiveZonesDto,
  TrainingSport,
  ZoneSet,
  ZoneSetCreateDto,
  ZoneSetDto,
  ZoneSetEdit,
  ZoneSetInput,
  ZoneSetReplaceDto,
} from '@/features/training/types'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'
import { fetchAllPages } from '@/services/pagination'

/**
 * Maps a raw zone set payload to the clean {@link ZoneSet} model, the single boundary where the
 * wire format (snake_case) is normalized. An absent sport collapses to `null` (all sports).
 *
 * @param dto - Raw zone set payload from the backend.
 * @returns The normalized zone set model.
 */
export function mapZoneSet(dto: ZoneSetDto): ZoneSet {
  return {
    id: dto.id,
    version: rowVersion(dto.version),
    kind: dto.kind,
    sport: dto.sport ?? null,
    method: dto.method,
    edgesPercent: dto.edges_percent,
  }
}

/**
 * Maps the zones in force for one kind.
 *
 * @param dto - Raw entry, absent when no set and no default applies.
 * @returns The normalized zones, or `null` when none apply.
 */
function mapEffectiveEntry(dto: EffectiveZonesDto['heart_rate']): EffectiveZones | null {
  return dto
    ? {
        method: dto.method,
        edgesPercent: dto.edges_percent,
        isDefault: dto.is_default,
        zoneSetId: dto.zone_set_id ?? null,
        edges: dto.edges ?? null,
      }
    : null
}

/**
 * Maps a raw effective-zones payload to the clean {@link EffectiveZonesByKind} model. A kind the
 * backend has no zones for collapses to `null`.
 *
 * @param dto - Raw effective-zones payload from the backend.
 * @returns The normalized zones per kind.
 */
export function mapEffectiveZones(dto: EffectiveZonesDto): EffectiveZonesByKind {
  return {
    heart_rate: mapEffectiveEntry(dto.heart_rate),
    power: mapEffectiveEntry(dto.power),
    pace: mapEffectiveEntry(dto.pace),
  }
}

/**
 * Fetches every saved zone set of the authenticated user.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The sets, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchZoneSets(signal?: AbortSignal): Promise<ZoneSet[]> {
  const dtos = await fetchAllPages<ZoneSetDto>('/training/zone-sets', undefined, { signal })
  return dtos.map(mapZoneSet)
}

/**
 * Fetches the zones in force today for a sport, with whether each is a default.
 *
 * @param sport - The sport, `null` for all sports.
 * @param signal - Optional abort signal for cancellation.
 * @returns The effective zones per kind, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchEffectiveZones(
  sport: TrainingSport | null,
  signal?: AbortSignal,
): Promise<EffectiveZonesByKind> {
  const query = sport ? `?${new URLSearchParams({ sport }).toString()}` : ''
  const dto = await apiFetch<EffectiveZonesDto>(`/training/zone-sets/effective${query}`, {
    signal,
  })
  return mapEffectiveZones(dto)
}

/**
 * Saves a set of zones.
 *
 * @param input - The clean zone set input.
 * @returns The created set, mapped to the clean model.
 * @throws {HttpError} When the request fails (409 for a second set of the kind and sport, 422 for a bad edge list).
 */
export async function createZoneSet(input: ZoneSetInput): Promise<ZoneSet> {
  const payload: ZoneSetCreateDto = {
    kind: input.kind,
    sport: input.sport,
    method: input.method,
    edges_percent: input.edgesPercent,
  }
  const dto = await apiFetch<ZoneSetDto>('/training/zone-sets', {
    method: 'POST',
    body: JSON.stringify(payload),
    idempotent: true,
  })
  return mapZoneSet(dto)
}

/**
 * Replaces the method and edges of a saved set.
 *
 * @param id - The zone set id.
 * @param edit - The new method and edges.
 * @param version - The version the form was loaded at, for `If-Match`.
 * @returns The updated set, mapped to the clean model.
 * @throws {HttpError} When the request fails, including 412 when stale and 400 when the method or edges do not fit the set.
 */
export async function replaceZoneSet(
  id: string,
  edit: ZoneSetEdit,
  version: number,
): Promise<ZoneSet> {
  const payload: ZoneSetReplaceDto = { method: edit.method, edges_percent: edit.edgesPercent }
  const dto = await apiFetch<ZoneSetDto>(`/training/zone-sets/${id}`, {
    method: 'PUT',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapZoneSet(dto)
}

/**
 * Deletes a saved set, so the default zones apply again.
 *
 * @param id - The zone set id.
 * @param version - The version the row was read at, for `If-Match`.
 * @throws {HttpError} When the request fails (412 when the set changed since it was read).
 */
export async function deleteZoneSet(id: string, version: number): Promise<void> {
  await apiFetch(`/training/zone-sets/${id}`, {
    method: 'DELETE',
    headers: ifMatchHeaders(version),
    responseType: 'void',
  })
}
