import {
  onlineManager,
  partialMatchKey,
  useMutation,
  useQueryClient,
  type QueryClient,
} from '@tanstack/vue-query'

import { queryKeys } from '@/services/queryKeys'

/**
 * Invalidates a domain except the sub-trees a write cannot have changed, so a
 * broad prefix does not refetch static or per-item data that is on screen.
 *
 * @param client - The active query client.
 * @param queryKey - The domain prefix to invalidate (e.g. `queryKeys.gears.all()`).
 * @param excludedKeys - Key prefixes under `queryKey` that stay as they are.
 * @param refetchType - `none` marks the queries stale without refetching the ones on screen; by default those are
 *   refetched.
 */
export function invalidateExcept(
  client: QueryClient,
  queryKey: readonly unknown[],
  excludedKeys: ReadonlyArray<readonly unknown[]>,
  refetchType?: 'none',
): Promise<void> {
  return client.invalidateQueries({
    queryKey,
    refetchType,
    predicate: (query) =>
      !excludedKeys.some((excluded) => partialMatchKey(query.queryKey, excluded)),
  })
}

/**
 * Marks activity-derived data stale after activities were added, changed or
 * removed: the activities domain plus the goal results, which count them and the training load, which is summed
 * from them.
 *
 * @param client - The active query client.
 * @param excludedKeys - Activity key prefixes the change cannot have affected.
 * @returns Resolves when the matching active queries have refetched.
 */
export function invalidateActivityData(
  client: QueryClient,
  excludedKeys: ReadonlyArray<readonly unknown[]> = [],
): Promise<void> {
  void client.invalidateQueries({ queryKey: queryKeys.goals.results() })
  void client.invalidateQueries({ queryKey: queryKeys.training.loads() })
  return invalidateExcept(client, queryKeys.activities.all(), excludedKeys)
}

/** Options for {@link useInvalidatingMutation}. */
export interface InvalidatingMutationOptions<TData, TVariables> {
  /** Mutation identity key (used for dedupe/observability). */
  mutationKey: readonly unknown[]
  /** The async write to perform. */
  mutationFn: (variables: TVariables) => Promise<TData>
  /**
   * Query key to invalidate once the mutation settles. Defaults to
   * `mutationKey`. Pass a broader domain prefix (e.g. `queryKeys.gears.all()`)
   * when a write should cascade to lists, detail, and derived totals.
   */
  invalidateKey?: readonly unknown[]
  /**
   * Key prefixes under {@link invalidateKey} that the write cannot have changed
   * and that therefore keep their cache (see {@link invalidateExcept}).
   */
  excludeKeys?: ReadonlyArray<readonly unknown[]>
  /** Further domain prefixes the write changes, invalidated in full once it settles. */
  alsoInvalidate?: ReadonlyArray<readonly unknown[]>
}

/**
 * Waits for a write's refetches unless the device goes offline first. A refetch that loses the
 * network pauses until it is back, so waiting would hold the write's outcome hostage to the
 * connection; TanStack's `refetchQueries` does not wait on a fetch that is already paused either.
 * The refetch still lands once the device is back online.
 *
 * @param refetch - Starts the refetches; called once the offline watch is in place, so no
 *   transition is missed.
 * @returns A promise that settles with the refetches, or when the device goes offline.
 */
function refetchedOrOffline(refetch: () => Promise<unknown>): Promise<unknown> {
  let unsubscribe = () => {}
  const offline = new Promise<void>((resolve) => {
    unsubscribe = onlineManager.subscribe((online) => {
      if (!online) resolve()
    })
  })
  return Promise.race([refetch(), offline]).finally(unsubscribe)
}

/**
 * Standard "write then invalidate" mutation — the reference pattern for
 * server-computed resources where an optimistic update would be guesswork
 * (the create/update/delete operations behind every CRUD domain). On settle it
 * invalidates the chosen domain key so every affected list, search, and detail
 * query refetches the server-authoritative state, and it settles only once the
 * queries on screen have refetched, or the device went offline, so `isPending`
 * and a caller's `onSuccess` cover the refetch too.
 *
 * Use the optimistic reference in `@/features/notifications/composables`
 * instead when the result is knowable client-side and instant feedback matters.
 *
 * @typeParam TData - The mutation's resolved value.
 * @typeParam TVariables - The mutation's input variables.
 * @param options - Mutation key, the write function, and the invalidation key.
 * @returns The TanStack Query mutation.
 */
export function useInvalidatingMutation<TData, TVariables>(
  options: InvalidatingMutationOptions<TData, TVariables>,
) {
  const client = useQueryClient()
  const invalidateKey = options.invalidateKey ?? options.mutationKey

  return useMutation<TData, Error, TVariables>({
    mutationKey: options.mutationKey,
    mutationFn: options.mutationFn,
    // Returning the refetches holds the mutation's success until they land, so a caller's own
    // callbacks (closing a form, enabling the next edit) never act on the data from before the
    // write.
    onSettled: () =>
      refetchedOrOffline(() =>
        Promise.all([
          invalidateExcept(client, invalidateKey, options.excludeKeys ?? []),
          ...(options.alsoInvalidate ?? []).map((queryKey) =>
            client.invalidateQueries({ queryKey }),
          ),
        ]),
      ),
  })
}
