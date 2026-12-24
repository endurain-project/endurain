import type {
  EffectiveThresholds,
  EffectiveThresholdsDto,
  Threshold,
  ThresholdCreateDto,
  ThresholdDto,
  ThresholdEdit,
  ThresholdInput,
  ThresholdUpdateDto,
  TrainingSport,
} from '@/features/training/types'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'
import { fetchAllPages } from '@/services/pagination'

/**
 * Maps a raw threshold payload to the clean {@link Threshold} model, the single boundary where the
 * wire format (snake_case) is normalized. An absent sport collapses to `null` (all sports).
 *
 * @param dto - Raw threshold payload from the backend.
 * @returns The normalized threshold model.
 */
export function mapThreshold(dto: ThresholdDto): Threshold {
  return {
    id: dto.id,
    version: rowVersion(dto.version),
    metric: dto.metric,
    sport: dto.sport ?? null,
    value: dto.value,
    effectiveFrom: dto.effective_from,
    source: dto.source,
    activityId: dto.activity_id ?? null,
  }
}

/**
 * Maps a raw effective-values payload to the clean {@link EffectiveThresholds} model. A metric the
 * backend knows no value for collapses to `null`.
 *
 * @param dto - Raw effective-values payload from the backend.
 * @returns The normalized effective values.
 */
export function mapEffective(dto: EffectiveThresholdsDto): EffectiveThresholds {
  const entry = (field: EffectiveThresholdsDto['max_hr']) =>
    field ? { value: field.value, source: field.source, asOf: field.as_of } : null
  return {
    max_hr: entry(dto.max_hr),
    resting_hr: entry(dto.resting_hr),
    threshold_hr: entry(dto.threshold_hr),
    ftp: entry(dto.ftp),
    threshold_pace: entry(dto.threshold_pace),
    css: entry(dto.css),
  }
}

/**
 * Fetches every threshold value of the authenticated user.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The values, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchThresholds(signal?: AbortSignal): Promise<Threshold[]> {
  const dtos = await fetchAllPages<ThresholdDto>('/training/thresholds', undefined, { signal })
  return dtos.map(mapThreshold)
}

/**
 * Fetches the values in force today, with where each came from.
 *
 * @param signal - Optional abort signal for cancellation.
 * @param sport - The sport the values are for; all sports when absent.
 * @returns The effective values, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchEffectiveThresholds(
  signal?: AbortSignal,
  sport?: TrainingSport | null,
): Promise<EffectiveThresholds> {
  const query = sport ? `?${new URLSearchParams({ sport }).toString()}` : ''
  const dto = await apiFetch<EffectiveThresholdsDto>(`/training/thresholds/effective${query}`, {
    signal,
  })
  return mapEffective(dto)
}

/**
 * Records a threshold value.
 *
 * @param input - The clean threshold input.
 * @returns The created value, mapped to the clean model.
 * @throws {HttpError} When the request fails (409 for a duplicate, 400 for a future date).
 */
export async function createThreshold(input: ThresholdInput): Promise<Threshold> {
  const payload: ThresholdCreateDto = {
    metric: input.metric,
    sport: input.sport,
    value: input.value,
    effective_from: input.effectiveFrom,
  }
  const dto = await apiFetch<ThresholdDto>('/training/thresholds', {
    method: 'POST',
    body: JSON.stringify(payload),
    idempotent: true,
  })
  return mapThreshold(dto)
}

/**
 * Changes the value or the date of a recorded threshold.
 *
 * @param id - The threshold id.
 * @param edit - The new value and date.
 * @param version - The version the form was loaded at, for `If-Match`.
 * @returns The updated value, mapped to the clean model.
 * @throws {HttpError} When the request fails, including 412 when stale.
 */
export async function updateThreshold(
  id: string,
  edit: ThresholdEdit,
  version: number,
): Promise<Threshold> {
  const payload: ThresholdUpdateDto = { value: edit.value, effective_from: edit.effectiveFrom }
  const dto = await apiFetch<ThresholdDto>(`/training/thresholds/${id}`, {
    method: 'PATCH',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapThreshold(dto)
}

/**
 * Deletes a recorded threshold value.
 *
 * @param id - The threshold id.
 * @param version - The version the row was read at, for `If-Match`.
 * @throws {HttpError} When the request fails (412 when the value changed since it was read).
 */
export async function deleteThreshold(id: string, version: number): Promise<void> {
  await apiFetch(`/training/thresholds/${id}`, {
    method: 'DELETE',
    headers: ifMatchHeaders(version),
    responseType: 'void',
  })
}
