import { computed, type MaybeRefOrGetter, ref, toValue, watch } from 'vue'
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/vue-query'

import {
  type BulkImportUndo,
  fetchBulkImport,
  fetchBulkImportItems,
  undoBulkImport,
} from '@/features/import/services/import'
import { invalidateActivityData } from '@/composables/useInvalidatingMutation'
import { useJobQuery } from '@/composables/useJobQuery'
import {
  isJobOf,
  isTerminalJobState,
  listJobs,
  listOpenJobs,
  runningJobId,
  seedJob,
} from '@/services/jobStatus'
import { queryKeys } from '@/services/queryKeys'

/** How many past imports each slice of the list holds. */
const IMPORTS_PER_SLICE = 10

/** How long to wait between progress polls of a running undo. */
const UNDO_POLL_MS = 2000

/**
 * Lists the user's bulk imports, newest first, a slice at a time.
 *
 * @returns The TanStack infinite-query result; each page is a slice of jobs.
 */
export function useBulkImportsQuery() {
  return useInfiniteQuery({
    queryKey: queryKeys.jobs.list('activity_bulk_import'),
    queryFn: async ({ pageParam, signal }) => {
      const slice = await listJobs(
        { kind: 'activity_bulk_import', cursor: pageParam, numRecords: IMPORTS_PER_SLICE },
        signal,
      )
      return {
        // The list is filtered by kind on the server; the check narrows the type and drops nothing.
        items: slice.items.filter((job) => isJobOf(job, 'activity_bulk_import')),
        nextCursor: slice.next_cursor ?? undefined,
      }
    },
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (slice) => slice.nextCursor,
  })
}

/**
 * Reads what is left of a bulk import and what undoing it would do. Always stale: any screen can
 * delete or change what the import created.
 *
 * @param id - The import's job id.
 * @returns The TanStack Query result for the summary.
 */
export function useBulkImportQuery(id: MaybeRefOrGetter<string>) {
  return useQuery({
    queryKey: computed(() => queryKeys.bulkImports.detail(toValue(id))),
    queryFn: ({ signal }) => fetchBulkImport(toValue(id), signal),
    staleTime: 0,
  })
}

/**
 * Reads one page of what a bulk import created or added to.
 *
 * @param id - The import's job id.
 * @param page - Reactive 1-based page number.
 * @param pageSize - Reactive page size.
 * @returns The TanStack Query result for the page.
 */
export function useBulkImportItemsQuery(
  id: MaybeRefOrGetter<string>,
  page: MaybeRefOrGetter<number>,
  pageSize: MaybeRefOrGetter<number>,
) {
  return useQuery({
    queryKey: computed(() =>
      queryKeys.bulkImports.items(toValue(id), {
        page: toValue(page),
        numRecords: toValue(pageSize),
      }),
    ),
    queryFn: ({ signal }) =>
      fetchBulkImportItems(toValue(id), toValue(page), toValue(pageSize), signal),
    placeholderData: keepPreviousData,
    staleTime: 0,
  })
}

/**
 * Undoes one bulk import and follows the undo to its end. An undo started before the page loaded,
 * or in another tab, is picked up too.
 *
 * @param importId - The import's job id.
 * @returns `start`, the mutation that asks for the undo; `job`, the undo's current state or `null`;
 *   and `running`, whether it still works.
 */
export function useBulkImportUndo(importId: string) {
  const client = useQueryClient()
  const openUndos = useQuery({
    queryKey: queryKeys.jobs.open('activity_bulk_import_undo'),
    queryFn: ({ signal }) => listOpenJobs('activity_bulk_import_undo', signal),
    staleTime: 0,
  })
  const startedId = ref<string | null>(null)
  // Kept once found, so the undo's outcome still shows after it leaves the open jobs.
  watch(
    () => openUndos.data.value?.find((undo) => undo.bulk_import_id === importId)?.id,
    (id) => {
      startedId.value ??= id ?? null
    },
    { immediate: true },
  )
  const followed = useJobQuery<'activity_bulk_import_undo'>(startedId, { intervalMs: UNDO_POLL_MS })
  const job = computed(() => followed.data.value ?? null)

  const start = useMutation<BulkImportUndo, Error, void>({
    mutationFn: () => undoBulkImport(importId),
    onSuccess: (undo) => {
      seedJob(client, undo)
      startedId.value = undo.id
    },
    onError: (error) => {
      const running = runningJobId(error)
      // A 409 names the import itself while that still runs, which is not an undo to follow.
      if (running !== null && running !== importId) {
        startedId.value = running
      }
    },
  })

  watch(
    () => job.value?.status,
    (status) => {
      if (status !== undefined && isTerminalJobState(status)) {
        void invalidateActivityData(client)
        void client.invalidateQueries({ queryKey: queryKeys.gears.all() })
        void client.invalidateQueries({ queryKey: queryKeys.health.all() })
        void client.invalidateQueries({ queryKey: queryKeys.bulkImports.all() })
      }
    },
  )

  return {
    start,
    job,
    running: computed(
      () => start.isPending.value || (job.value !== null && !isTerminalJobState(job.value.status)),
    ),
  }
}
