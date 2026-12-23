import type { ActivityIngestionJob } from '@/features/upload/types'
import { apiFetch } from '@/services/http'
import type { Schemas } from '@/types'

/** The gear types a Strava export file carries, from the generated API client. */
export type StravaGearImportType = Schemas['StravaGearImportType']

/** Multipart form-field name every upload endpoint here expects. */
const UPLOAD_FIELD = 'file'

/**
 * How the files of a bulk import are laid out: plain activity files, or a
 * provider's own export. A closed set the server also validates.
 */
export type BulkImportSource = 'generic' | 'strava' | 'garmin'

/**
 * Starts a bulk import of the files the user placed in their own folder on the
 * server. The folder is packed and staged in the background; the response is the
 * single job to poll for progress.
 *
 * @param source - The folder's layout.
 * @returns The accepted import job, in the pending state.
 * @throws {HttpError} `409` when an import is already running, `400` when the
 *   folder holds nothing importable.
 */
export async function bulkImportFromFolder(
  source: BulkImportSource,
): Promise<ActivityIngestionJob> {
  return apiFetch<ActivityIngestionJob>(`/activities/bulk-import/folder?source=${source}`, {
    method: 'POST',
  })
}

/**
 * Uploads a ZIP archive of activity files (or a provider export) for import.
 *
 * Resolves when the server has the archive, not when it is imported: the import
 * runs in batches on a worker and the returned job is polled for progress. The
 * original filename is only the multipart part name; the server names the stored
 * file itself. The call sends an `Idempotency-Key`, so the replay after a 401 refresh returns the first
 * request's job instead of starting the import twice.
 *
 * @param file - The ZIP archive.
 * @param source - The archive's layout.
 * @param onProgress - Told the whole percentage of the archive sent so far.
 * @returns The accepted import job, in the pending state.
 * @throws {HttpError} `409` when an import is already running, `400` when the
 *   archive holds nothing importable, `413` when it is too large.
 */
export async function bulkImportFromArchive(
  file: File,
  source: BulkImportSource,
  onProgress: (percent: number) => void,
): Promise<ActivityIngestionJob> {
  const formData = new FormData()
  formData.append(UPLOAD_FIELD, file, file.name)
  return apiFetch<ActivityIngestionJob>(`/activities/bulk-import?source=${source}`, {
    method: 'POST',
    body: formData,
    idempotent: true,
    // An archive can be hundreds of MiB.
    timeoutMs: 0,
    onUploadProgress: onProgress,
  })
}

/** What is left of a bulk import and what undoing it would do, from the generated API client. */
export type BulkImport = Schemas['BulkImportRead']

/** How much of each kind a bulk import's summary or undo counts, from the generated API client. */
export type BulkImportItemCounts = Schemas['BulkImportItemCounts']

/** One activity, gear, component or health record a bulk import created or added to, from the generated API client. */
export type BulkImportItem = Schemas['BulkImportItemRead']

/** One page of a bulk import's items, from the generated API client. */
export type BulkImportItemsPage = Schemas['Page_BulkImportItemRead_']

/** An undo of a bulk import, from the generated API client. */
export type BulkImportUndo = Schemas['BulkImportUndoStatus']

/**
 * Reads what is left of a bulk import and what undoing it would delete and keep.
 *
 * @param id - The import's job id.
 * @param signal - Optional abort signal for cancellation.
 * @returns The import's summary.
 * @throws {HttpError} `404` when the user has no such import.
 */
export function fetchBulkImport(id: string, signal?: AbortSignal): Promise<BulkImport> {
  return apiFetch<BulkImport>(`/activities/bulk-import/${encodeURIComponent(id)}`, { signal })
}

/**
 * Reads one page of what a bulk import created or added to, the activities first.
 *
 * @param id - The import's job id.
 * @param page - The 1-based page number.
 * @param numRecords - The page size.
 * @param signal - Optional abort signal for cancellation.
 * @returns The page.
 * @throws {HttpError} `404` when the user has no such import.
 */
export function fetchBulkImportItems(
  id: string,
  page: number,
  numRecords: number,
  signal?: AbortSignal,
): Promise<BulkImportItemsPage> {
  const params = new URLSearchParams({
    page_number: String(page),
    num_records: String(numRecords),
  })
  return apiFetch<BulkImportItemsPage>(
    `/activities/bulk-import/${encodeURIComponent(id)}/items?${params.toString()}`,
    { signal },
  )
}

/**
 * Starts deleting what a bulk import created.
 *
 * @param id - The import's job id.
 * @returns The accepted undo job.
 * @throws {HttpError} `409` when the import or an undo of it is still running, `404` when the user has no such import.
 */
export function undoBulkImport(id: string): Promise<BulkImportUndo> {
  return apiFetch<BulkImportUndo>(`/activities/bulk-import/${encodeURIComponent(id)}/undo`, {
    method: 'POST',
  })
}

/** What a Strava gear CSV import created and skipped, from the generated API client. */
export type StravaImportResult = Schemas['StravaGearImportResult']

/** What a Strava components CSV import created and skipped, from the generated API client. */
export type StravaComponentImportResult = Schemas['StravaComponentImportResult']

/**
 * Imports gear from a Strava export's `bikes.csv` or `shoes.csv` (completes synchronously).
 *
 * @param file - The CSV file.
 * @param gearType - Which export file it is.
 * @returns How many gear entries were created and how many rows were skipped.
 * @throws {HttpError} When the request fails (e.g. wrong headers).
 */
export async function importStravaGear(
  file: File,
  gearType: StravaGearImportType,
): Promise<StravaImportResult> {
  const formData = new FormData()
  formData.append(UPLOAD_FIELD, file, file.name)
  return apiFetch<StravaImportResult>(`/strava/import/gear?gear_type=${gearType}`, {
    method: 'POST',
    body: formData,
  })
}

/**
 * Imports bike components from a Strava export's `components.csv` (completes synchronously).
 *
 * @param file - The CSV file.
 * @returns How many components were created and how many rows were skipped.
 * @throws {HttpError} When the request fails (e.g. wrong headers).
 */
export async function importStravaComponents(file: File): Promise<StravaComponentImportResult> {
  const formData = new FormData()
  formData.append(UPLOAD_FIELD, file, file.name)
  return apiFetch<StravaComponentImportResult>('/strava/import/components', {
    method: 'POST',
    body: formData,
  })
}
