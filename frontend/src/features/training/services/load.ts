import type {
  ActivityTrainingLoad,
  ActivityTrainingLoadDto,
  TrainingLoadRange,
  TrainingLoadSeries,
  TrainingLoadSeriesDto,
  TrainingLoadSettings,
  TrainingLoadSettingsDto,
  TrainingLoadSettingsUpdateDto,
} from '@/features/training/types'
import type { PeriodRange } from '@/utils/datetime'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'
import { fetchAllPages } from '@/services/pagination'
import { daysBetween } from '@/utils/datetime'

/**
 * Maps a raw series payload to the clean {@link TrainingLoadSeries} model, the single boundary where the wire
 * format (snake_case) is normalized.
 *
 * @param dto - Raw series payload from the backend.
 * @returns The normalized series.
 */
export function mapTrainingLoadSeries(dto: TrainingLoadSeriesDto): TrainingLoadSeries {
  return {
    startDate: dto.start_date,
    endDate: dto.end_date,
    days: dto.days.map((day) => ({
      date: day.date,
      load: day.load,
      byType: day.by_type.map((part) => ({ activityType: part.activity_type, load: part.load })),
      fitness: day.fitness,
      fatigue: day.fatigue,
      form: day.form,
    })),
    updating: dto.updating,
    lockedDays: dto.locked_through ? daysBetween(dto.start_date, dto.locked_through) + 1 : 0,
    detailDays: dto.detail_days,
    week: {
      detailLocked: dto.week.detail_locked,
      load: dto.week.load,
      changePercent: dto.week.change_percent,
      previousLoads: dto.week.previous_loads,
    },
    trend: {
      detailLocked: dto.trend.detail_locked,
      changePercent: dto.trend.change_percent,
      averageLoad: dto.trend.average_load,
    },
  }
}

/**
 * Maps a raw per-activity payload to the clean {@link ActivityTrainingLoad} model. The threshold collapses to
 * `null` unless the metric, value and source are all present.
 *
 * @param dto - Raw per-activity payload from the backend.
 * @returns The normalized activity load.
 */
export function mapActivityTrainingLoad(dto: ActivityTrainingLoadDto): ActivityTrainingLoad {
  const { threshold_metric: metric, threshold_value: value, threshold_source: source } = dto
  return {
    activityId: dto.activity_id,
    detailLocked: dto.detail_locked,
    load: dto.load ?? null,
    intensityFactor: dto.intensity_factor ?? null,
    method: dto.method ?? null,
    threshold: metric && value != null && source ? { metric, value, source } : null,
    missingThresholds: dto.missing_thresholds,
  }
}

/**
 * Maps a raw settings payload to the clean {@link TrainingLoadSettings} model.
 *
 * @param dto - Raw settings payload from the backend.
 * @returns The normalized settings.
 */
export function mapTrainingLoadSettings(dto: TrainingLoadSettingsDto): TrainingLoadSettings {
  return {
    heartRateFirstSports: dto.heart_rate_first_sports,
    version: rowVersion(dto.version),
  }
}

/**
 * Fetches the daily fitness, fatigue and form of a date window. A window that reaches today is asked for without
 * an end date: the backend ends it on the user's today in their own timezone, which the browser's clock may not
 * match, and refuses a later end.
 *
 * @param range - The window's first day and, for a window in the past, its last.
 * @param signal - Optional abort signal for cancellation.
 * @returns The series, mapped to the clean model.
 * @throws {HttpError} When the request fails (400 for a window the backend refuses).
 */
export async function fetchTrainingLoad(
  range: TrainingLoadRange,
  signal?: AbortSignal,
): Promise<TrainingLoadSeries> {
  const query = new URLSearchParams({ start_date: range.startDate })
  if (range.endDate) {
    query.set('end_date', range.endDate)
  }
  const dto = await apiFetch<TrainingLoadSeriesDto>(`/training/load?${query.toString()}`, {
    signal,
  })
  return mapTrainingLoadSeries(dto)
}

/**
 * Fetches the training load of one of the authenticated user's activities.
 *
 * @param id - The activity id.
 * @param signal - Optional abort signal for cancellation.
 * @returns The activity load, mapped to the clean model.
 * @throws {HttpError} When the request fails (404 for an activity that is not the caller's).
 */
export async function fetchActivityTrainingLoad(
  id: string,
  signal?: AbortSignal,
): Promise<ActivityTrainingLoad> {
  const dto = await apiFetch<ActivityTrainingLoadDto>(`/training/load/activities/${id}`, { signal })
  return mapActivityTrainingLoad(dto)
}

/**
 * Fetches the training load of every activity the authenticated user recorded between two dates, each on the day of
 * the timezone it was recorded in.
 *
 * @param range - The first and the last day.
 * @param signal - Optional abort signal for cancellation.
 * @returns The activity loads, newest activity first; a multisport activity is one entry, without its legs.
 * @throws {HttpError} When a request fails.
 */
export async function fetchActivityTrainingLoads(
  { startDate, endDate }: PeriodRange,
  signal?: AbortSignal,
): Promise<ActivityTrainingLoad[]> {
  const params = new URLSearchParams({ start_date: startDate, end_date: endDate })
  const dtos = await fetchAllPages<ActivityTrainingLoadDto>('/training/load/activities', params, {
    signal,
  })
  return dtos.map(mapActivityTrainingLoad)
}

/**
 * Fetches how the authenticated user's training load is measured.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The settings, mapped to the clean model.
 * @throws {HttpError} When the request fails.
 */
export async function fetchTrainingLoadSettings(
  signal?: AbortSignal,
): Promise<TrainingLoadSettings> {
  const dto = await apiFetch<TrainingLoadSettingsDto>('/training/load/settings', { signal })
  return mapTrainingLoadSettings(dto)
}

/**
 * Replaces how the authenticated user's training load is measured.
 *
 * @param settings - Every sport to measure by heart rate first, and the version the settings were read at.
 * @returns The stored settings, mapped to the clean model.
 * @throws {HttpError} When the request fails, including 412 when stale.
 */
export async function updateTrainingLoadSettings(
  settings: TrainingLoadSettings,
): Promise<TrainingLoadSettings> {
  const payload: TrainingLoadSettingsUpdateDto = {
    heart_rate_first_sports: settings.heartRateFirstSports,
  }
  const dto = await apiFetch<TrainingLoadSettingsDto>('/training/load/settings', {
    method: 'PUT',
    headers: ifMatchHeaders(settings.version),
    body: JSON.stringify(payload),
  })
  return mapTrainingLoadSettings(dto)
}
