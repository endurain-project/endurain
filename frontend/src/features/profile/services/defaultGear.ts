import type { DefaultGear, DefaultGearDto, DefaultGearUpdateDto } from '@/features/profile/types'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'

/**
 * Maps a raw default-gear payload to the clean {@link DefaultGear} model — the
 * single boundary where the backend wire format (snake_case) is normalized.
 *
 * @param dto - Raw default-gear payload from the backend.
 * @returns The normalized default-gear model.
 */
export function mapDefaultGear(dto: DefaultGearDto): DefaultGear {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    assignments: Object.fromEntries(
      (dto.assignments ?? []).map((assignment) => [assignment.activity_type, assignment.gear_ids]),
    ),
  }
}

/**
 * Builds the update wire payload from a {@link DefaultGear}. The backend replaces the default gear of each listed
 * activity type and ties the record to the authenticated user, so the body carries only the assignments.
 *
 * @param gear - The default gear (already merged with any edits); an empty list clears a type's default.
 * @returns The snake-cased update body.
 */
export function toDefaultGearWire(gear: DefaultGear): DefaultGearUpdateDto {
  return {
    assignments: Object.entries(gear.assignments).map(([activityType, gearIds]) => ({
      activity_type: activityType as DefaultGearUpdateDto['assignments'][number]['activity_type'],
      gear_ids: gearIds ?? [],
    })),
  }
}

/**
 * Fetches the authenticated user's default-gear assignments.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The default gear, or `null` when no record exists yet.
 * @throws {HttpError} When the request fails.
 */
export async function fetchDefaultGear(signal?: AbortSignal): Promise<DefaultGear | null> {
  const dto = await apiFetch<DefaultGearDto | null>('/profile/default-gear', { signal })
  return dto ? mapDefaultGear(dto) : null
}

/**
 * Updates the authenticated user's default-gear assignments.
 *
 * @param gear - The full default-gear record to persist (with edits merged), carrying the version it was loaded at.
 * @returns The updated default gear, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function updateDefaultGear(gear: DefaultGear): Promise<DefaultGear> {
  const dto = await apiFetch<DefaultGearDto>('/profile/default-gear', {
    method: 'PATCH',
    headers: ifMatchHeaders(gear.version),
    body: JSON.stringify(toDefaultGearWire(gear)),
  })
  return mapDefaultGear(dto)
}
