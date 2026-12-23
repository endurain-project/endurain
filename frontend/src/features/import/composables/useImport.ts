import { computed, ref, watch, type Ref } from 'vue'
import { type QueryClient, useMutation, useQueryClient } from '@tanstack/vue-query'

import { invalidateActivityData } from '@/composables/useInvalidatingMutation'
import { useJobQuery, useLatestJobQuery } from '@/composables/useJobQuery'
import { useTrackedUpload } from '@/composables/useTrackedUpload'
import { isTerminalJobState, refreshLatestJobOnConflict, seedJob } from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'
import {
  type BulkImportSource,
  bulkImportFromArchive,
  bulkImportFromFolder,
  importStravaComponents,
  importStravaGear,
  type StravaComponentImportResult,
  type StravaImportResult,
} from '@/features/import/services/import'
import type { ActivityIngestionJob } from '@/features/upload/types'

/** How long to wait between progress polls of a running import. */
const PROGRESS_POLL_MS = 3000

/**
 * Shows an accepted import at once, on its card and in the list of past imports.
 *
 * @param client - The active query client.
 * @param job - The accepted import.
 */
function showAcceptedImport(client: QueryClient, job: ActivityIngestionJob): void {
  seedJob(client, job)
  void client.invalidateQueries({ queryKey: queryKeys.jobs.list('activity_bulk_import') })
}

/** Starts a bulk import of the files in the user's folder on the server. */
export function useBulkImportFromFolderMutation() {
  const client = useQueryClient()
  return useMutation<ActivityIngestionJob, Error, BulkImportSource>({
    mutationFn: (source) => bulkImportFromFolder(source),
    onSuccess: (job) => showAcceptedImport(client, job),
    onError: (error) => refreshLatestJobOnConflict(client, 'activity_bulk_import', error),
  })
}

/**
 * Uploads a ZIP archive for bulk import. The upload goes on when the user leaves the page, so the outcome is
 * reported through the callbacks given here, which run even then, unlike those given to `mutate`.
 *
 * @param source - The archive's layout.
 * @param callbacks - Report to the user that the import was accepted, or why not.
 * @returns The mutation, which takes the archive, and the percentage sent, `null` when no upload runs.
 */
export function useBulkImportFromArchiveMutation(
  source: BulkImportSource,
  callbacks: { onAccepted: () => void; onError: (error: Error) => void },
) {
  const client = useQueryClient()
  const { percent, track } = useTrackedUpload(`bulk-import:${source}`)
  const mutation = useMutation<ActivityIngestionJob, Error, File>({
    mutationFn: (file) => track((onProgress) => bulkImportFromArchive(file, source, onProgress)),
    onSuccess: (job) => {
      showAcceptedImport(client, job)
      callbacks.onAccepted()
    },
    onError: (error) => {
      refreshLatestJobOnConflict(client, 'activity_bulk_import', error)
      callbacks.onError(error)
    },
  })
  return { ...mutation, percent }
}

/**
 * Follows one bulk import until it reaches a terminal state.
 *
 * A bulk import is worked through in batches over minutes or hours, so unlike a
 * single upload it is followed by a query that stops on its own, and the caller
 * keeps only the job id. A finished import has created activities and may have
 * brought in health records, so both are refreshed once it ends.
 *
 * @param jobId - The accepted import's job id, or `null` when none is running.
 * @returns The query; `data` is the job's current progress.
 */
export function useBulkImportJobQuery(jobId: Ref<string | null>) {
  const client = useQueryClient()
  const query = useJobQuery<'activity_bulk_import'>(jobId, { intervalMs: PROGRESS_POLL_MS })
  watch(
    () => query.data.value?.status,
    (status) => {
      if (status !== undefined && isTerminalJobState(status)) {
        void invalidateActivityData(client)
        void client.invalidateQueries({ queryKey: queryKeys.health.all() })
        void client.invalidateQueries({ queryKey: queryKeys.jobs.list('activity_bulk_import') })
        void client.invalidateQueries({ queryKey: queryKeys.bulkImports.all() })
      }
    },
  )
  return query
}

/**
 * Finds the user's latest bulk import of one source and follows it to a terminal state, so an
 * import started earlier (a page reload, another tab) shows again while it runs. An import that
 * was already finished when first read is not shown; one seen running, started here or named by
 * a 409 stays visible after it ends, so the user sees the outcome. An import of the other source
 * is ignored.
 *
 * @param source - The archive layout this screen imports.
 * @returns The import job's current state, or `null` when there is none to show.
 */
export function useBulkImportJob(source: BulkImportSource) {
  const latest = useLatestJobQuery('activity_bulk_import')
  const mine = computed(() => {
    const job = latest.data.value
    return job && job.import_source === source ? job : null
  })
  const jobId = computed(() => mine.value?.id ?? null)
  const followed = useBulkImportJobQuery(jobId)
  const current = computed(() => followed.data.value ?? mine.value)

  const seenActiveId = ref<string | null>(null)
  watch(
    current,
    (job) => {
      if (job && !isTerminalJobState(job.status)) {
        seenActiveId.value = job.id
      }
    },
    { immediate: true },
  )

  return computed(() => {
    const job = current.value
    return job && (!isTerminalJobState(job.status) || seenActiveId.value === job.id) ? job : null
  })
}

/** Imports Strava bikes from an uploaded CSV; refreshes gear lists on success. */
export function useImportStravaBikesMutation() {
  const client = useQueryClient()
  return useMutation<StravaImportResult, Error, File>({
    mutationFn: (file) => importStravaGear(file, 'bike'),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.gears.all() })
    },
  })
}

/** Imports Strava shoes from an uploaded CSV; refreshes gear lists on success. */
export function useImportStravaShoesMutation() {
  const client = useQueryClient()
  return useMutation<StravaImportResult, Error, File>({
    mutationFn: (file) => importStravaGear(file, 'shoes'),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.gears.all() })
    },
  })
}

/** Imports Strava bike components from an uploaded CSV; refreshes gear lists on success. */
export function useImportStravaComponentsMutation() {
  const client = useQueryClient()
  return useMutation<StravaComponentImportResult, Error, File>({
    mutationFn: (file) => importStravaComponents(file),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.gears.all() })
    },
  })
}
