/**
 * Health service — the DTO ↔ domain boundary for the `/health` area. Maps the
 * snake-cased generated OpenAPI shapes to the clean health models so the raw
 * DTOs never leak into composables or components.
 */

import type { Schemas } from '@/types'
import type { PeriodRange } from '@/utils/datetime'
import type {
  FastingEntry,
  FastingEntryInput,
  FastingPage,
  FastingSnapshot,
  FastingStats,
  FastingStatus,
  HealthChartMetric,
  HealthChartSeries,
  HealthDashboard,
  HealthDataSource,
  HealthDataSourceInput,
  HealthDay,
  HealthInterval,
  HealthSourcedEntry,
  HealthSourceMetric,
  HealthSourcePriority,
  HealthTargets,
  HrvEntry,
  PoopEntry,
  PoopEntryInput,
  RestingHeartRateEntry,
  SleepEntry,
  SleepEntryInput,
  SleepListEntry,
  SleepStage,
  StepsEntry,
  StepsEntryInput,
  WaterEntry,
  WaterEntryInput,
  WeightEntry,
  WeightEntryInput,
} from '@/features/health/types'

import { apiFetch } from '@/services/http'
import { ifMatchHeaders, rowVersion } from '@/services/ifMatch'
import { fetchAllPages } from '@/services/pagination'
import { clientAppLabel } from '@/utils/clientApp'

type HealthTargetsDto = Schemas['HealthTargetsRead']
type HealthDashboardDto = Schemas['HealthDashboardResponse']
type HealthFastingDto = Schemas['HealthFastingDashboard']
type HealthFastingReadDto = Schemas['HealthFastingRead']
type HealthFastingStatsDto = Schemas['HealthFastingStatsResponse']
type HealthWeightDto = Schemas['HealthWeightRead']
type HealthStepsDto = Schemas['HealthStepsRead']
type HealthWaterDto = Schemas['HealthWaterRead']
type HealthPoopDto = Schemas['HealthPoopRead']
type HealthSleepDto = Schemas['HealthSleepRead']
type HealthSleepListDto = Schemas['HealthSleepListItem']
type HealthChartSeriesDto = Schemas['HealthChartSeries']
type HealthDataSourceDto = Schemas['HealthDataSourceRead']
type HealthSourcePriorityDto = Schemas['HealthSourcePriorityRead']

/** Maps a raw targets DTO to the clean {@link HealthTargets} model. */
function mapTargets(dto: HealthTargetsDto): HealthTargets {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    sleepSeconds: dto.sleep_seconds ?? null,
    steps: dto.steps ?? null,
    weightKg: dto.weight_kg ?? null,
    fastingSeconds: dto.fasting_seconds ?? null,
    waterMl: dto.water_ml ?? null,
    poopCount: dto.poop_count ?? null,
  }
}

/** Maps the raw fasting snapshot, or `null` when no session is present. */
function mapFasting(dto: HealthFastingDto | null | undefined): FastingSnapshot | null {
  if (!dto) return null
  return {
    startTime: dto.fast_start_time,
    status: dto.status,
    actualDurationSeconds: dto.actual_duration_seconds ?? null,
  }
}

/** Maps the consolidated dashboard DTO to the clean {@link HealthDashboard} model. */
function mapDashboard(dto: HealthDashboardDto): HealthDashboard {
  return {
    sleepSeconds: dto.sleep?.total_sleep_seconds ?? null,
    restingHeartRate: dto.sleep?.resting_heart_rate ?? null,
    hrvStatus: dto.sleep?.hrv_status ?? null,
    overnightHrv: dto.sleep?.overnight_hrv_ms ?? null,
    skinTempDeviation: dto.sleep?.avg_skin_temp_deviation ?? null,
    weightKg: dto.weight?.weight_kg ?? null,
    weightDate: dto.weight?.date ?? null,
    bmi: dto.weight?.bmi ?? null,
    steps: dto.steps?.steps ?? null,
    fasting: mapFasting(dto.fasting),
    waterMl: dto.water?.amount_ml ?? null,
    poopCount: dto.poop?.count ?? null,
    targets: dto.targets ? mapTargets(dto.targets) : null,
  }
}

/**
 * Fetches the authenticated user's health targets.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The user's health targets.
 * @throws {HttpError} When the request fails.
 */
export async function fetchHealthTargets(signal?: AbortSignal): Promise<HealthTargets> {
  const dto = await apiFetch<HealthTargetsDto>('/health/targets', { signal })
  return mapTargets(dto)
}

/**
 * Fetches the authenticated user's consolidated daily health dashboard and targets.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns Today's health metrics and configured targets.
 * @throws {HttpError} When the request fails.
 */
export async function fetchHealthDashboard(signal?: AbortSignal): Promise<HealthDashboard> {
  const dto = await apiFetch<HealthDashboardDto>('/health/stats/daily', { signal })
  return mapDashboard(dto)
}

/** Shared page/filter shape for paginated health-history endpoints. */
interface HealthHistoryParams {
  /** 1-based page number. */
  page: number
  /** Page size (records per page). */
  numRecords: number
  /** Time window to filter the history to. */
  interval: string
}

/** Shared backend list response shape for health-history endpoints. */
interface HealthHistoryResponse<Dto> {
  /** Total matching rows across all pages. */
  total: number
  /** Records in the current page. */
  items: Dto[]
}

/** Shared clean page shape returned by health-history services. */
interface HealthHistoryPage<Entry> {
  /** Domain records in the current page. */
  records: Entry[]
  /** Total matching rows across all pages. */
  total: number
}

/**
 * Pagination + interval filter for a paginated health-history request — the
 * single shape every metric's list endpoint accepts. The interval is widened
 * per zone (e.g. {@link HealthInterval}).
 */
export interface HealthListParams<Interval extends string = HealthInterval> {
  /** 1-based page number. */
  page: number
  /** Page size (records per page). */
  numRecords: number
  /** Time window to filter the history to. */
  interval: Interval
}

/** Builds the query string for a paginated health-history endpoint, plus any metric-specific filters. */
function buildHealthHistoryPath(
  resource: string,
  params: HealthHistoryParams,
  filters: Record<string, string>,
): string {
  const search = new URLSearchParams({
    page_number: String(params.page),
    num_records: String(params.numRecords),
    interval: params.interval,
    ...filters,
  })
  return `/health/${resource}?${search.toString()}`
}

/** Fetches and maps one paginated health-history page. */
async function fetchHealthHistoryPage<Dto, Entry>(
  resource: string,
  params: HealthHistoryParams,
  mapEntry: (dto: Dto) => Entry,
  signal?: AbortSignal,
  filters: Record<string, string> = {},
): Promise<HealthHistoryPage<Entry>> {
  const response = await apiFetch<HealthHistoryResponse<Dto>>(
    buildHealthHistoryPath(resource, params, filters),
    { signal },
  )
  return { records: response.items.map(mapEntry), total: response.total }
}

/** The day shape the `/days` endpoint of every metric with several data sources answers with. */
interface HealthDayDto<Dto> {
  /** The day as `yyyy-mm-dd`. */
  date: string
  /** The day's records, the one used for the day first. */
  records: Dto[]
}

/**
 * Builds the reader of a metric's history by day, each day with the record of every data source.
 *
 * @param resource - The `/health/<resource>` path segment.
 * @param mapEntry - Maps a raw record to the clean domain entry.
 * @param filters - Metric-specific filters to send with every request.
 * @returns A `(params, signal)` reader of one page of days, newest first; its total counts days.
 */
function createHealthDaysReader<Dto, Entry>(
  resource: string,
  mapEntry: (dto: Dto) => Entry,
  filters?: Record<string, string>,
) {
  return (
    params: HealthListParams,
    signal?: AbortSignal,
  ): Promise<HealthHistoryPage<HealthDay<Entry>>> =>
    fetchHealthHistoryPage(
      `${resource}/days`,
      params,
      (dto: HealthDayDto<Dto>) => ({ date: dto.date, records: dto.records.map(mapEntry) }),
      signal,
      filters,
    )
}

/** Endpoint of each metric's aggregated chart series, relative to `/health`. */
const CHART_PATHS: Record<HealthChartMetric, string> = {
  sleep: 'sleep/chart',
  rhr: 'sleep/chart/resting-heart-rate',
  hrv: 'sleep/chart/overnight-hrv',
  steps: 'steps/chart',
  weight: 'weight/chart',
  water: 'water/chart',
  poop: 'poop/chart',
}

/** Reads a metric's chart series for the window the query parameters name. */
async function fetchChartSeries(
  metric: HealthChartMetric,
  window: Record<string, string>,
  signal?: AbortSignal,
): Promise<HealthChartSeries> {
  const search = new URLSearchParams(window)
  const dto = await apiFetch<HealthChartSeriesDto>(
    `/health/${CHART_PATHS[metric]}?${search.toString()}`,
    { signal },
  )
  return { bucket: dto.bucket, points: dto.points.map(({ date, value }) => ({ date, value })) }
}

/**
 * Fetches a metric aggregated over an interval: one point per day, week or month depending on the
 * interval, so the chart covers the whole range in a single small request.
 *
 * @param metric - The metric to chart.
 * @param interval - The time window to chart.
 * @param signal - Optional abort signal for cancellation.
 * @returns The interval's bucket size and its points, oldest first.
 * @throws {HttpError} When the request fails.
 */
export async function fetchHealthChart(
  metric: HealthChartMetric,
  interval: HealthInterval,
  signal?: AbortSignal,
): Promise<HealthChartSeries> {
  return fetchChartSeries(metric, { interval }, signal)
}

/**
 * Fetches a metric aggregated between two dates; up to a year is one point per day.
 *
 * @param metric - The metric to read.
 * @param range - The first and the last day.
 * @param signal - Optional abort signal for cancellation.
 * @returns The bucket size and the points of the days that have data, oldest first.
 * @throws {HttpError} When the request fails.
 */
export async function fetchHealthChartRange(
  metric: HealthChartMetric,
  { startDate, endDate }: PeriodRange,
  signal?: AbortSignal,
): Promise<HealthChartSeries> {
  return fetchChartSeries(metric, { start_date: startDate, end_date: endDate }, signal)
}

/** Creates a health resource and maps the returned record. */
async function createHealthResource<Dto, Entry, Payload extends object>(
  resource: string,
  payload: Payload,
  mapEntry: (dto: Dto) => Entry,
): Promise<Entry> {
  const dto = await apiFetch<Dto>(`/health/${resource}`, {
    method: 'POST',
    body: JSON.stringify(payload),
    idempotent: true,
  })
  return mapEntry(dto)
}

/** Changes the given fields of a health resource record and maps the returned record. */
async function updateHealthResource<Dto, Entry, Payload extends object>(
  resource: string,
  id: string,
  payload: Payload,
  version: number,
  mapEntry: (dto: Dto) => Entry,
): Promise<Entry> {
  const dto = await apiFetch<Dto>(`/health/${resource}/${id}`, {
    method: 'PATCH',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapEntry(dto)
}

/** Deletes a single health-history record, conditional on the version the caller read. */
async function deleteHealthResource(resource: string, id: string, version: number): Promise<void> {
  await apiFetch<void>(`/health/${resource}/${id}`, {
    method: 'DELETE',
    headers: ifMatchHeaders(version),
    responseType: 'void',
  })
}

/** Updates a subset of the health-targets record and maps the response. */
async function updateHealthTargets(
  payload: Schemas['HealthTargetsUpdate'],
  version: number,
): Promise<HealthTargets> {
  const dto = await apiFetch<HealthTargetsDto>('/health/targets', {
    method: 'PATCH',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapTargets(dto)
}

/** The fetch/create/update/delete surface a standard paginated metric exposes. */
interface HealthCrudService<Entry, Input> {
  /** Fetches one filtered page of history and maps each record. */
  fetch: (params: HealthListParams, signal?: AbortSignal) => Promise<HealthHistoryPage<Entry>>
  /** Creates a record, which is refused when the day already has one, and maps the response. */
  create: (input: Input) => Promise<Entry>
  /** Changes an existing record, conditional on the version the caller read, and maps the response. */
  update: (id: string, input: Input, version: number) => Promise<Entry>
  /** Deletes a record, conditional on the version the caller read. */
  remove: (id: string, version: number) => Promise<void>
}

/**
 * Builds the standard fetch/create/update/delete surface for a health metric
 * whose create and update share the same snake-cased wire fields (every metric
 * except fasting). Collapses each zone's service down to its unique `mapEntry`
 * and `toWireFields`.
 *
 * @param resource - The `/health/<resource>` path segment.
 * @param mapEntry - Maps a raw DTO to the clean domain entry.
 * @param toWireFields - Maps the clean input to the shared snake-cased payload.
 * @returns The metric's CRUD service.
 */
function createHealthCrudService<Dto, Entry, Wire extends object, Input>(
  resource: string,
  mapEntry: (dto: Dto) => Entry,
  toWireFields: (input: Input) => Wire,
): HealthCrudService<Entry, Input> {
  return {
    fetch: (params, signal) => fetchHealthHistoryPage(resource, params, mapEntry, signal),
    create: (input) => createHealthResource(resource, toWireFields(input), mapEntry),
    update: (id, input, version) =>
      updateHealthResource(resource, id, toWireFields(input), version, mapEntry),
    remove: (id, version) => deleteHealthResource(resource, id, version),
  }
}

/**
 * Builds an updater for a single health-targets field. The returned function
 * sends only the one field so a stale local copy never clobbers the user's other
 * targets, and names the version it read so a concurrent change is refused.
 *
 * @param field - The snake-cased targets field this updater writes.
 * @returns A `(version, value)` updater that PATCHes the single field.
 */
function createHealthTargetUpdater<Field extends keyof Schemas['HealthTargetsUpdate']>(
  field: Field,
) {
  return (version: number, value: Schemas['HealthTargetsUpdate'][Field]): Promise<HealthTargets> =>
    // The key is statically constrained to a valid targets field, so the
    // assembled object is a valid partial targets update.
    updateHealthTargets({ [field]: value } as Schemas['HealthTargetsUpdate'], version)
}

/** Maps what a raw record says about its data source. */
function mapSource(
  dto: Pick<HealthStepsDto, 'data_source_id' | 'source'>,
): Pick<HealthSourcedEntry, 'dataSourceId' | 'source'> {
  return { dataSourceId: dto.data_source_id, source: dto.source }
}

/** Maps a raw weight DTO to the clean {@link WeightEntry} model. */
function mapWeightEntry(dto: HealthWeightDto): WeightEntry {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    date: dto.date,
    weightKg: dto.weight_kg ?? null,
    bmi: dto.bmi ?? null,
    bodyFatPct: dto.body_fat_percent ?? null,
    bodyWaterPct: dto.body_water_percent ?? null,
    boneMassKg: dto.bone_mass_kg ?? null,
    muscleMassKg: dto.muscle_mass_kg ?? null,
    ...mapSource(dto),
  }
}

/**
 * Translates the clean weight input into the backend's shared wire fields
 * (snake_case) common to the create and update payloads.
 *
 * @param input - The clean weight input (masses already in kilograms).
 * @returns The snake-cased weight fields.
 */
function toWeightWireFields(input: WeightEntryInput): Schemas['HealthWeightCreate'] {
  return {
    date: input.date,
    weight_kg: input.weightKg,
    body_fat_percent: input.bodyFatPct,
    body_water_percent: input.bodyWaterPct,
    bone_mass_kg: input.boneMassKg,
    muscle_mass_kg: input.muscleMassKg,
  }
}

const weightService = createHealthCrudService('weight', mapWeightEntry, toWeightWireFields)

/** Fetches one filtered page of the user's days with a weight, each with every source's record. */
export const fetchWeightDays = createHealthDaysReader('weight', mapWeightEntry)
/** Creates a weight entry, which is refused when the user already entered one for the day. */
export const createWeightEntry = weightService.create
/** Updates an existing weight entry (echoing id + user_id). */
export const updateWeightEntry = weightService.update
/** Deletes a weight entry. */
export const deleteWeightEntry = weightService.remove
/** Updates only the user's weight target, preserving the other targets. */
export const updateWeightTarget = createHealthTargetUpdater('weight_kg')

/** Maps a raw steps DTO to the clean {@link StepsEntry} model. */
function mapStepsEntry(dto: HealthStepsDto): StepsEntry {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    date: dto.date ?? null,
    steps: dto.steps ?? null,
    ...mapSource(dto),
  }
}

/**
 * Translates the clean steps input into the backend's shared wire fields
 * (snake_case) common to the create and update payloads.
 *
 * @param input - The clean steps input.
 * @returns The wire fields for a steps create/update payload.
 */
function toStepsWireFields(input: StepsEntryInput): Schemas['HealthStepsCreate'] {
  return {
    date: input.date,
    steps: input.steps,
  }
}

const stepsService = createHealthCrudService('steps', mapStepsEntry, toStepsWireFields)

/** Fetches one filtered page of the user's days with steps, each with every source's record. */
export const fetchStepsDays = createHealthDaysReader('steps', mapStepsEntry)
/** Creates a steps entry, which is refused when the user already entered one for the day. */
export const createStepsEntry = stepsService.create
/** Updates an existing steps entry (echoing id + user_id). */
export const updateStepsEntry = stepsService.update
/** Deletes a steps entry. */
export const deleteStepsEntry = stepsService.remove
/** Updates only the user's daily steps target, preserving the other targets. */
export const updateStepsTarget = createHealthTargetUpdater('steps')

/** Maps a raw water DTO to the clean {@link WaterEntry} model. */
function mapWaterEntry(dto: HealthWaterDto): WaterEntry {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    date: dto.date ?? null,
    amountMl: dto.amount_ml ?? null,
    ...mapSource(dto),
  }
}

/**
 * Translates the clean water input into the backend's shared wire fields
 * (snake_case) common to the create and update payloads.
 *
 * @param input - The clean water input (amount already in millilitres).
 * @returns The wire fields for a water create/update payload.
 */
function toWaterWireFields(input: WaterEntryInput): Schemas['HealthWaterCreate'] {
  return {
    date: input.date,
    amount_ml: input.amountMl,
  }
}

const waterService = createHealthCrudService('water', mapWaterEntry, toWaterWireFields)

/** Fetches one filtered page of the user's days with water, each with every source's record. */
export const fetchWaterDays = createHealthDaysReader('water', mapWaterEntry)
/** Creates a water entry, which is refused when the user already entered one for the day. */
export const createWaterEntry = waterService.create
/** Updates an existing water entry (echoing id + user_id). */
export const updateWaterEntry = waterService.update
/** Deletes a water entry. */
export const deleteWaterEntry = waterService.remove
/** Updates only the user's daily water target, preserving the other targets. */
export const updateWaterTarget = createHealthTargetUpdater('water_ml')

/** Maps a raw poop DTO to the clean {@link PoopEntry} model. */
function mapPoopEntry(dto: HealthPoopDto): PoopEntry {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    dateTime: dto.date_time ?? null,
    bristolType: dto.bristol_type ?? null,
    color: dto.color ?? null,
    notes: dto.notes ?? null,
  }
}

/**
 * Translates the clean poop input into the backend's shared wire fields
 * (snake_case) common to the create and update payloads. The source is
 * intentionally omitted so the backend defaults it to manual.
 *
 * @param input - The clean poop input.
 * @returns The wire fields for a poop create/update payload.
 */
function toPoopWireFields(input: PoopEntryInput): Schemas['HealthPoopCreate'] {
  return {
    date_time: input.dateTime,
    bristol_type: input.bristolType,
    color: input.color,
    notes: input.notes,
  }
}

const poopService = createHealthCrudService('poop', mapPoopEntry, toPoopWireFields)

/** Fetches one filtered page of the user's bowel-movement history. */
export const fetchPoopEntries = poopService.fetch
/**
 * Creates a bowel-movement entry. Unlike the other metrics, many poop records
 * can exist per day, so the backend always inserts a new record.
 */
export const createPoopEntry = poopService.create
/** Updates an existing bowel-movement entry (echoing id + user_id). */
export const updatePoopEntry = poopService.update
/** Deletes a bowel-movement entry. */
export const deletePoopEntry = poopService.remove
/** Updates only the user's daily bowel-movement target, preserving the others. */
export const updatePoopTarget = createHealthTargetUpdater('poop_count')

/** Maps a raw sleep list DTO to the clean {@link RestingHeartRateEntry} model. */
function mapRhrEntry(dto: HealthSleepListDto): RestingHeartRateEntry {
  return {
    id: dto.id,
    date: dto.date ?? null,
    restingHeartRate: dto.resting_heart_rate ?? null,
    ...mapSource(dto),
  }
}

/**
 * Fetches one page of the user's days with a resting heart rate.
 *
 * RHR has no endpoint of its own: the backend records it as a field on each sleep session, so this
 * reads the sleep history filtered to the days whose used night carries a resting heart rate.
 */
export const fetchRhrDays = createHealthDaysReader('sleep', mapRhrEntry, {
  has_resting_heart_rate: 'true',
})

/** Maps a raw sleep list DTO to the clean {@link HrvEntry} model. */
function mapHrvEntry(dto: HealthSleepListDto): HrvEntry {
  return {
    id: dto.id,
    date: dto.date ?? null,
    overnightHrv: dto.overnight_hrv_ms ?? null,
    hrvStatus: dto.hrv_status ?? null,
    ...mapSource(dto),
  }
}

/**
 * Fetches one page of the user's days with an overnight heart rate variability, read from the
 * sleep history like {@link fetchRhrDays}.
 */
export const fetchHrvDays = createHealthDaysReader('sleep', mapHrvEntry, {
  has_overnight_hrv: 'true',
})

/** Maps a raw fasting DTO to the clean {@link FastingEntry} model. */
function mapFastingEntry(dto: HealthFastingReadDto): FastingEntry {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    fastStartTime: dto.fast_start_time ?? null,
    fastEndTime: dto.fast_end_time ?? null,
    fastingType: dto.fasting_type ?? null,
    targetDurationSeconds: dto.target_duration_seconds ?? null,
    actualDurationSeconds: dto.actual_duration_seconds ?? null,
    status: dto.status ?? null,
    notes: dto.notes ?? null,
    source: dto.source ?? null,
  }
}

/** Maps the raw fasting-stats DTO to the clean {@link FastingStats} model. */
function mapFastingStats(dto: HealthFastingStatsDto): FastingStats {
  return {
    totalFasts: dto.total_fasts,
    currentStreak: dto.current_streak,
    longestStreak: dto.longest_streak,
    avgDurationSeconds: dto.avg_duration_seconds ?? null,
    totalFastingSeconds: dto.total_fasting_seconds,
    completionRate: dto.completion_rate,
  }
}

/**
 * Fetches one page of the authenticated user's fasting history.
 *
 * @param params - Page number, size, and the interval filter.
 * @param signal - Optional abort signal for cancellation.
 * @returns The page's fasting sessions (mapped) plus the total record count.
 * @throws {HttpError} When the request fails.
 */
export async function fetchFastingEntries(
  { page, numRecords, interval }: HealthListParams,
  signal?: AbortSignal,
): Promise<FastingPage> {
  return fetchHealthHistoryPage('fasting', { page, numRecords, interval }, mapFastingEntry, signal)
}

/**
 * Fetches every fasting session the authenticated user started between two dates.
 *
 * @param range - The first and the last day, in the user's timezone.
 * @param signal - Optional abort signal for cancellation.
 * @returns The fasting sessions, newest first.
 * @throws {HttpError} When a request fails.
 */
export async function fetchFastingRange(
  { startDate, endDate }: PeriodRange,
  signal?: AbortSignal,
): Promise<FastingEntry[]> {
  const params = new URLSearchParams({ start_date: startDate, end_date: endDate })
  const dtos = await fetchAllPages<HealthFastingReadDto>('/health/fasting', params, { signal })
  return dtos.map(mapFastingEntry)
}

/**
 * Fetches the authenticated user's active (in-progress) fasting session.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The active fasting session, or `null` when none is in progress.
 * @throws {HttpError} When the request fails.
 */
export async function fetchActiveFasting(signal?: AbortSignal): Promise<FastingEntry | null> {
  const dto = await apiFetch<HealthFastingReadDto | null>('/health/fasting/active', { signal })
  return dto ? mapFastingEntry(dto) : null
}

/**
 * Fetches the authenticated user's aggregate fasting statistics.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The fasting statistics (streaks, totals, completion rate).
 * @throws {HttpError} When the request fails.
 */
export async function fetchFastingStats(signal?: AbortSignal): Promise<FastingStats> {
  const dto = await apiFetch<HealthFastingStatsDto>('/health/fasting/stats', { signal })
  return mapFastingStats(dto)
}

/**
 * Starts a new fasting session. The backend rejects a second active fast, so
 * the caller only exposes this when no session is in progress. The server
 * records user-started fasts as manual.
 *
 * @param input - The clean fasting input (start time, type, target, notes).
 * @returns The persisted fasting session.
 * @throws {HttpError} When the request fails (e.g. an active fast already exists).
 */
export async function createFastingEntry(input: FastingEntryInput): Promise<FastingEntry> {
  const payload: Schemas['HealthFastingCreate'] = {
    fast_start_time: input.fastStartTime,
    fasting_type: input.fastingType,
    target_duration_seconds: input.targetDurationSeconds,
    notes: input.notes,
  }
  return createHealthResource('fasting', payload, mapFastingEntry)
}

/**
 * Updates an existing fasting session.
 *
 * @param id - The fasting record id.
 * @param userId - The owning user id (echoed back to the backend).
 * @param input - The clean fasting input.
 * @returns The persisted fasting session.
 * @throws {HttpError} When the request fails.
 */
export async function updateFastingEntry(
  id: string,
  input: FastingEntryInput,
  version: number,
): Promise<FastingEntry> {
  const payload: Schemas['HealthFastingUpdate'] = {
    fast_start_time: input.fastStartTime,
    fast_end_time: input.fastEndTime,
    fasting_type: input.fastingType,
    target_duration_seconds: input.targetDurationSeconds,
    status: input.status,
    notes: input.notes,
  }
  return updateHealthResource('fasting', id, payload, version, mapFastingEntry)
}

/**
 * Ends an in-progress fasting session, recording the end time and the final
 * status (completed when the goal was reached, broken when ended early, or
 * cancelled to discard it).
 *
 * @param id - The fasting record id.
 * @param fastEndTime - ISO end timestamp of the fast.
 * @param status - The final status to record.
 * @param version - The row version the session was read at, for `If-Match`.
 * @returns The persisted fasting session.
 * @throws {HttpError} When the request fails, including 412 when the session changed meanwhile.
 */
export async function completeFastingEntry(
  id: string,
  fastEndTime: string,
  status: FastingStatus,
  version: number,
): Promise<FastingEntry> {
  const payload: Schemas['HealthFastingComplete'] = { fast_end_time: fastEndTime, status }
  const dto = await apiFetch<HealthFastingReadDto>(`/health/fasting/${id}/complete`, {
    method: 'POST',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapFastingEntry(dto)
}

/**
 * Deletes a fasting session.
 *
 * @param id - The fasting record id.
 * @param version - The row version the session was read at, for `If-Match`.
 * @throws {HttpError} When the request fails (`412` when the session changed since it was read).
 */
export async function deleteFastingEntry(id: string, version: number): Promise<void> {
  await deleteHealthResource('fasting', id, version)
}

/** Updates only the user's fasting-duration target, preserving the other targets. */
export const updateFastingTarget = createHealthTargetUpdater('fasting_seconds')

/** Maps a raw sleep-stage DTO to the clean {@link SleepStage} model. */
function mapSleepStage(dto: NonNullable<HealthSleepDto['sleep_stages']>[number]): SleepStage {
  return {
    stageType: dto.stage_type ?? null,
    startTimeGmt: dto.start_time_gmt ?? null,
    endTimeGmt: dto.end_time_gmt ?? null,
    durationSeconds: dto.duration_seconds ?? null,
  }
}

/** Maps the sleep fields the list and the single-record read share. */
function mapSleepFields(
  dto: Omit<HealthSleepListDto, 'has_sleep_stages'>,
): Omit<SleepListEntry, 'hasSleepStages'> {
  return {
    id: dto.id,
    userId: dto.user_id,
    version: rowVersion(dto.version),
    date: dto.date ?? null,
    sleepStartTimeLocal: dto.sleep_start_time_local ?? null,
    sleepEndTimeLocal: dto.sleep_end_time_local ?? null,
    totalSleepSeconds: dto.total_sleep_seconds ?? null,
    deepSleepSeconds: dto.deep_sleep_seconds ?? null,
    lightSleepSeconds: dto.light_sleep_seconds ?? null,
    remSleepSeconds: dto.rem_sleep_seconds ?? null,
    awakeSleepSeconds: dto.awake_sleep_seconds ?? null,
    sleepScoreOverall: dto.sleep_score_overall ?? null,
    sleepScoreDuration: dto.sleep_score_duration ?? null,
    sleepScoreQuality: dto.sleep_score_quality ?? null,
    sleepScoreOrigin: dto.sleep_score_origin ?? null,
    deepPercentageScore: dto.deep_percentage_score ?? null,
    lightPercentageScore: dto.light_percentage_score ?? null,
    remPercentageScore: dto.rem_percentage_score ?? null,
    awakeCountScore: dto.awake_count_score ?? null,
    restingHeartRate: dto.resting_heart_rate ?? null,
    avgHeartRate: dto.avg_heart_rate ?? null,
    minHeartRate: dto.min_heart_rate ?? null,
    maxHeartRate: dto.max_heart_rate ?? null,
    avgSkinTempDeviation: dto.avg_skin_temp_deviation ?? null,
    avgSkinTemp: dto.avg_skin_temp_celsius ?? null,
    hrvStatus: dto.hrv_status ?? null,
    overnightHrv: dto.overnight_hrv_ms ?? null,
    overnightHrvSdnn: dto.overnight_hrv_sdnn_ms ?? null,
    avgSpo2: dto.avg_spo2_percent ?? null,
    lowestSpo2: dto.lowest_spo2_percent ?? null,
    highestSpo2: dto.highest_spo2_percent ?? null,
    avgRespiration: dto.avg_respiration ?? null,
    lowestRespiration: dto.lowest_respiration ?? null,
    highestRespiration: dto.highest_respiration ?? null,
    avgSleepStress: dto.avg_sleep_stress ?? null,
    awakeCount: dto.awake_count ?? null,
    ...mapSource(dto),
  }
}

/** Maps a raw sleep list row to the clean {@link SleepListEntry} model, which has no stage rows. */
function mapSleepListEntry(dto: HealthSleepListDto): SleepListEntry {
  return { ...mapSleepFields(dto), hasSleepStages: dto.has_sleep_stages }
}

/** Maps a raw sleep DTO to the clean {@link SleepEntry} model. */
function mapSleepEntry(dto: HealthSleepDto): SleepEntry {
  return { ...mapSleepFields(dto), sleepStages: (dto.sleep_stages ?? []).map(mapSleepStage) }
}

/**
 * Translates a clean {@link SleepStage} into the backend's wire shape. The
 * stage type is constrained to the backend enum (`0` deep … `3` awake) by the
 * form's stage-type selector, so a cast here is safe.
 */
function toSleepStageWire(
  stage: SleepStage,
): NonNullable<Schemas['HealthSleepCreate']['sleep_stages']>[number] {
  return {
    stage_type: stage.stageType,
    start_time_gmt: stage.startTimeGmt,
    end_time_gmt: stage.endTimeGmt,
    duration_seconds: stage.durationSeconds,
  }
}

/**
 * Translates the clean sleep input into the backend's shared wire fields
 * (snake_case) common to the create and update payloads. The source is
 * intentionally omitted so the backend keeps it manual for user-entered nights.
 *
 * @param input - The clean sleep input (durations already in seconds).
 * @returns The wire fields for a sleep create/update payload.
 */
function toSleepWireFields(input: SleepEntryInput): Schemas['HealthSleepCreate'] {
  return {
    date: input.date,
    sleep_start_time_local: input.sleepStartTimeLocal,
    sleep_end_time_local: input.sleepEndTimeLocal,
    total_sleep_seconds: input.totalSleepSeconds,
    deep_sleep_seconds: input.deepSleepSeconds,
    light_sleep_seconds: input.lightSleepSeconds,
    rem_sleep_seconds: input.remSleepSeconds,
    awake_sleep_seconds: input.awakeSleepSeconds,
    resting_heart_rate: input.restingHeartRate,
    avg_heart_rate: input.avgHeartRate,
    min_heart_rate: input.minHeartRate,
    max_heart_rate: input.maxHeartRate,
    avg_skin_temp_deviation: input.avgSkinTempDeviation,
    avg_spo2_percent: input.avgSpo2,
    lowest_spo2_percent: input.lowestSpo2,
    highest_spo2_percent: input.highestSpo2,
    awake_count: input.awakeCount,
    avg_sleep_stress: input.avgSleepStress,
    sleep_stages: input.sleepStages.map(toSleepStageWire),
  }
}

const sleepService = createHealthCrudService('sleep', mapSleepEntry, toSleepWireFields)

/**
 * Fetches one filtered page of the user's days with sleep, each with every source's night. The
 * records carry no stage timeline.
 */
export const fetchSleepDays = createHealthDaysReader('sleep', mapSleepListEntry)

/**
 * Fetches one sleep record with its stage timeline. The entry's version is the one an edit sends
 * as `If-Match`.
 *
 * @param id - The sleep record id.
 * @param signal - Optional abort signal for cancellation.
 * @returns The full sleep entry.
 * @throws {HttpError} When the request fails.
 */
export async function fetchSleepEntry(id: string, signal?: AbortSignal): Promise<SleepEntry> {
  const dto = await apiFetch<HealthSleepDto>(`/health/sleep/${id}`, { signal })
  return mapSleepEntry(dto)
}
/** Creates a sleep entry, which is refused when the user already entered one for the day. */
export const createSleepEntry = sleepService.create
/** Updates an existing sleep entry (echoing id + user_id). */
export const updateSleepEntry = sleepService.update
/** Deletes a sleep entry. */
export const deleteSleepEntry = sleepService.remove
/** Updates only the user's sleep-duration target, preserving the other targets. */
export const updateSleepTarget = createHealthTargetUpdater('sleep_seconds')

/** Maps a raw data source DTO to the clean {@link HealthDataSource} model. */
function mapDataSource(dto: HealthDataSourceDto): HealthDataSource {
  return {
    id: dto.id,
    version: rowVersion(dto.version),
    kind: dto.kind,
    provider: dto.provider,
    name: dto.name,
    apiKeyId: dto.api_key_id,
    appId: dto.app_id,
    appName: dto.app_name,
    origin: clientAppLabel({ appId: dto.origin_app, appName: dto.origin_name }),
    createdAt: dto.created_at,
  }
}

/** Maps a raw source order DTO to the clean {@link HealthSourcePriority} model. */
function mapSourcePriority(dto: HealthSourcePriorityDto): HealthSourcePriority {
  return {
    metric: dto.metric,
    dataSourceIds: dto.data_source_ids,
    version: rowVersion(dto.version),
  }
}

/**
 * Fetches every data source of the user, oldest first.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns The data sources.
 * @throws {HttpError} When a request fails.
 */
export async function fetchDataSources(signal?: AbortSignal): Promise<HealthDataSource[]> {
  const items = await fetchAllPages<HealthDataSourceDto>('/health/data-sources', undefined, {
    signal,
  })
  return items.map(mapDataSource)
}

/**
 * Renames a client data source or changes the API key that writes with it.
 *
 * @param id - The data source to change.
 * @param input - The fields to change; a field left out keeps its value.
 * @param version - The row version the caller read, for `If-Match`.
 * @returns The changed data source.
 * @throws {HttpError} When the request fails.
 */
export async function updateDataSource(
  id: string,
  input: HealthDataSourceInput,
  version: number,
): Promise<HealthDataSource> {
  const payload: Schemas['HealthDataSourceUpdate'] = {
    name: input.name,
    api_key_id: input.apiKeyId,
  }
  const dto = await apiFetch<HealthDataSourceDto>(`/health/data-sources/${id}`, {
    method: 'PATCH',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapDataSource(dto)
}

/**
 * Fetches the order the user's data sources are used in, for every metric.
 *
 * @param signal - Optional abort signal for cancellation.
 * @returns One order per metric.
 * @throws {HttpError} When a request fails.
 */
export async function fetchSourcePriorities(signal?: AbortSignal): Promise<HealthSourcePriority[]> {
  const items = await fetchAllPages<HealthSourcePriorityDto>(
    '/health/data-sources/priorities',
    undefined,
    { signal },
  )
  return items.map(mapSourcePriority)
}

/**
 * Saves another order of the user's data sources for a metric.
 *
 * @param metric - The metric the order applies to.
 * @param dataSourceIds - The data sources, first wins.
 * @param version - The row version the caller read, for `If-Match`.
 * @returns The saved order.
 * @throws {HttpError} When the request fails.
 */
export async function replaceSourcePriority(
  metric: HealthSourceMetric,
  dataSourceIds: string[],
  version: number,
): Promise<HealthSourcePriority> {
  const payload: Schemas['HealthSourcePriorityReplace'] = { data_source_ids: dataSourceIds }
  const dto = await apiFetch<HealthSourcePriorityDto>(`/health/data-sources/priorities/${metric}`, {
    method: 'PUT',
    headers: ifMatchHeaders(version),
    body: JSON.stringify(payload),
  })
  return mapSourcePriority(dto)
}
