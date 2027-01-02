import { computed, type ComputedRef, type MaybeRefOrGetter, type Ref, toValue } from 'vue'
import { storeToRefs } from 'pinia'
import {
  type QueryClient,
  keepPreviousData,
  skipToken,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/vue-query'

import type {
  Activity,
  ActivityDetailLock,
  ActivityEditInput,
  ActivityExportFormat,
  ActivityMedia,
  ActivityOwner,
  ActivityStreams,
  ActivitySummary,
  ManualActivityInput,
  TrimWindow,
} from '@/features/activities/types'
import type { Gear, GearType } from '@/features/gears/types'
import type { Units } from '@/features/activities/utils/format'

import { ACTIVITY_ROW_INDEPENDENT_KEYS, queryKeys } from '@/services/queryKeys'
import {
  invalidateActivityData,
  useInvalidatingMutation,
} from '@/composables/useInvalidatingMutation'
import { isProblem } from '@/services/problems'
import { useCurrentUser } from '@/features/auth/composables/useCurrentUser'
import {
  DEFAULT_PUBLIC_SERVER_SETTINGS,
  fetchPublicServerSettings,
} from '@/features/config/services/serverSettings'
import { useAuthStore } from '@/features/auth/stores/auth'
import { fetchGearsByType } from '@/features/gears/services/gears'
import { unpinActivity } from '@/features/activities/composables/usePinnedActivities'
import {
  createManualActivity,
  deleteActivity,
  downloadActivityFile,
  editActivity,
  exportActivityFile,
  fetchActivity,
  fetchActivityClimbs,
  fetchActivityDetail,
  fetchActivityLaps,
  fetchActivityLegs,
  fetchActivityLengths,
  fetchActivitySets,
  fetchActivityStreams,
  fetchActivityWorkoutSteps,
  fetchTrimPreview,
  refetchActivityFileFromGarmin,
  setActivityGear,
  trimActivity,
} from '@/features/activities/services/activities'
import {
  deleteActivityMedia,
  fetchActivityMedia,
  uploadActivityMedia,
} from '@/features/activities/services/activityMedia'
import { activityTypeIsMultisport } from '@/features/activities/utils/activityType'

/** Resolves a reactive activity id to its string, or `''` when unavailable. */
function resolveId(id: MaybeRefOrGetter<string | null>): string {
  return toValue(id) ?? ''
}

/**
 * Loads a single activity. Reads the authenticated endpoint when logged in and
 * the public shareable-link endpoint otherwise, so the same route serves owners
 * and public viewers. Gated on a valid id.
 *
 * The response also carries the activity's laps, pool lengths, sets, climbs, best efforts, workout steps and legs, its media, its
 * owner, the format of its original file and whether its detail is locked, which are seeded into the caches
 * of their own queries, so those make no request. A collection
 * that did not arrive in full is left to its own query, which reads every page. The media is empty
 * while the activity hides its photos from the viewer, which is also what the media route answers.
 *
 * @param id - Reactive activity id from the route.
 * @returns The TanStack query result; data is `null` when not found/accessible.
 */
export function useActivityQuery(id: MaybeRefOrGetter<string | null>) {
  const client = useQueryClient()
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.detail(resolveId(id))),
    queryFn: async ({ signal }) => {
      const activityId = resolveId(id)
      const detail = await fetchActivityDetail(activityId, {
        authenticated: auth.isAuthenticated,
        signal,
      })
      if (!detail) {
        return null
      }
      if (detail.activity.userId !== null) {
        client.setQueryData(queryKeys.activities.owner(detail.activity.userId), detail.owner)
      }
      client.setQueryData(queryKeys.activities.detailLock(activityId), detail.detailLock)
      client.setQueryData(queryKeys.activities.media(activityId), detail.activity.media)
      if (auth.isAuthenticated) {
        client.setQueryData(
          queryKeys.activities.originalFile(activityId),
          detail.originalFileFormat,
        )
      }
      if (detail.laps) {
        client.setQueryData(queryKeys.activities.laps(activityId), detail.laps)
      }
      if (detail.sets) {
        client.setQueryData(queryKeys.activities.sets(activityId), detail.sets)
      }
      if (detail.lengths) {
        client.setQueryData(queryKeys.activities.lengths(activityId), detail.lengths)
      }
      if (detail.climbs) {
        client.setQueryData(queryKeys.activities.climbs(activityId), detail.climbs)
      }
      if (detail.bestEfforts) {
        client.setQueryData(
          queryKeys.activities.activityBestEfforts(activityId),
          detail.bestEfforts,
        )
      }
      if (detail.workoutSteps) {
        client.setQueryData(queryKeys.activities.workoutSteps(activityId), detail.workoutSteps)
      }
      if (detail.legs) {
        client.setQueryData(queryKeys.activities.legs(activityId), detail.legs)
      }
      return detail.activity
    },
    enabled: computed(() => resolveId(id) !== ''),
  })
}

/**
 * Reads the format of the activity's original file from the cache the activity detail seeds; it
 * makes no request of its own.
 *
 * @param id - Reactive activity id.
 * @returns The TanStack query result; data is the format (`fit`, `gpx` or `tcx`), `null` when the
 *   activity has none or the viewer is not its owner, and `undefined` until the detail is read.
 */
export function useActivityOriginalFileQuery(id: MaybeRefOrGetter<string | null>) {
  return useQuery<string | null>({
    queryKey: computed(() => queryKeys.activities.originalFile(resolveId(id))),
    queryFn: skipToken,
  })
}

/**
 * Reads whether the activity's detail is locked from the cache the activity detail seeds; it makes
 * no request of its own.
 *
 * @param id - Reactive activity id.
 * @returns The TanStack query result; data is `undefined` until the detail is read.
 */
export function useActivityDetailLockQuery(id: MaybeRefOrGetter<string | null>) {
  return useQuery<ActivityDetailLock>({
    queryKey: computed(() => queryKeys.activities.detailLock(resolveId(id))),
    queryFn: skipToken,
  })
}

/**
 * Builds the reader of one full activity (`GET /activities/{id}`, with the private notes and the
 * current version) that an edit started from a list row needs. Every call reads the server, so the
 * version the edit sends as `If-Match` is the current one.
 *
 * @returns A function resolving to the full activity, or `null` when it is missing or not visible.
 * @throws {HttpError} From the returned function, when the request fails.
 */
export function useFullActivityReader() {
  const client = useQueryClient()

  return (id: string): Promise<Activity | null> =>
    client.fetchQuery({
      queryKey: queryKeys.activities.full(id),
      queryFn: () => fetchActivity(id),
      staleTime: 0,
    })
}

/**
 * Reads the activity owner's public-facing identity (name + avatar) from the cache the activity
 * detail and the feeds seed; it makes no request of its own. The owner viewing their own activity
 * is resolved by the callers from the cached current user.
 *
 * @param activity - Reactive activity supplying the owner's user id.
 * @returns The TanStack query result; data is `null` when the owner is hidden and `undefined`
 *   until a response that carries it has been read.
 */
export function useActivityOwnerQuery(
  activity: MaybeRefOrGetter<Pick<Activity, 'userId'> | null | undefined>,
) {
  const ownerId = computed(() => toValue(activity)?.userId ?? null)

  return useQuery<ActivityOwner | null>({
    queryKey: computed(() => queryKeys.activities.owner(ownerId.value ?? '')),
    queryFn: skipToken,
  })
}

/**
 * Loads an activity's metric streams. Gated on a valid id and an explicit
 * `enabled` flag so the view only fetches once the activity itself has loaded
 * (avoiding doomed requests when a public activity is not shareable).
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate (typically "activity loaded").
 * @returns The TanStack query result for the streams.
 */
export function useActivityStreamsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.streams(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityStreams(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * Loads an activity's laps. Gated like {@link useActivityStreamsQuery}.
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate (typically "activity loaded").
 * @returns The TanStack query result for the laps.
 */
export function useActivityLapsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.laps(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityLaps(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * Loads the legs of a multisport activity, earliest start first. Gated like
 * {@link useActivityStreamsQuery}; the view only enables it for a multisport activity or a leg.
 *
 * @param id - Reactive id of the multisport activity.
 * @param enabled - Reactive gate (typically "the activity is a multisport activity or a leg").
 * @returns The TanStack query result for the legs.
 */
export function useActivityLegsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery<ActivitySummary[]>({
    queryKey: computed(() => queryKeys.activities.legs(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityLegs(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * The samples of the legs of a multisport activity, one per leg in leg order (`null` for a leg without any). Each leg's streams are read through the same query (and key) as the leg's own page, so
 * either page finds them cached.
 *
 * @param legIds - Reactive ids of the legs, in leg order.
 * @param enabled - Reactive gate (typically "there are legs to show and the viewer may see the map").
 * @returns A reactive list of each leg's samples, index-aligned with `legIds`; each `null` until loaded.
 */
export function useActivityLegsStreams(
  legIds: MaybeRefOrGetter<string[]>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQueries({
    queries: computed(() =>
      toValue(legIds).map((legId) => ({
        queryKey: queryKeys.activities.streams(legId),
        queryFn: ({ signal }: { signal: AbortSignal }) =>
          fetchActivityStreams(legId, { authenticated: auth.isAuthenticated, signal }),
        enabled: toValue(enabled),
        staleTime: 5 * 60_000,
      })),
    ),
    combine: (results): (ActivityStreams | null)[] => results.map((result) => result.data ?? null),
  })
}

/**
 * Loads an activity's planned workout steps. Gated like
 * {@link useActivityStreamsQuery}; the view only enables it for activity types
 * that carry workout data (strength sessions, swims).
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate ("activity loaded" + workout-capable type).
 * @returns The TanStack query result for the workout steps.
 */
export function useActivityWorkoutStepsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.workoutSteps(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityWorkoutSteps(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * Loads an activity's performed workout sets. Gated like
 * {@link useActivityWorkoutStepsQuery}.
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate ("activity loaded" + workout-capable type).
 * @returns The TanStack query result for the workout sets.
 */
export function useActivitySetsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.sets(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivitySets(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * Loads an activity's pool lengths. Gated like {@link useActivityStreamsQuery}.
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate (typically "activity loaded").
 * @returns The TanStack query result for the lengths.
 */
export function useActivityLengthsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.lengths(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityLengths(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/**
 * Loads an activity's climbs. Gated like {@link useActivityStreamsQuery}.
 *
 * @param id - Reactive activity id.
 * @param enabled - Reactive gate (typically "activity loaded").
 * @returns The TanStack query result for the climbs.
 */
export function useActivityClimbsQuery(
  id: MaybeRefOrGetter<string | null>,
  enabled: MaybeRefOrGetter<boolean>,
) {
  const auth = useAuthStore()

  return useQuery({
    queryKey: computed(() => queryKeys.activities.climbs(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityClimbs(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== '' && toValue(enabled)),
    staleTime: 5 * 60_000,
  })
}

/** The gear the activity gear picker offers, and whether every list it needs has loaded. */
export interface ActivityGearOptions {
  /** Each gear type's gears; a type is missing until its gears have loaded. */
  gearsByType: Partial<Record<GearType, Gear[]>>
  /** Whether a list is still loading. */
  isPending: boolean
  /** Whether a list failed to load. */
  isError: boolean
  /** Refetches every list. */
  refetch: () => void
}

/**
 * The gears that can be associated with an activity, per gear type it takes, for the activity gear picker. Each type
 * is read through the same query (and key) as any other list of gears of that type. Gated on authentication.
 *
 * @param gearTypes - Reactive gear types the activity takes; empty when it takes none.
 * @returns A reactive {@link ActivityGearOptions}.
 */
export function useActivityGearOptionsQuery(gearTypes: MaybeRefOrGetter<readonly GearType[]>) {
  const auth = useAuthStore()

  return useQueries({
    queries: computed(() =>
      toValue(gearTypes).map((gearType) => ({
        queryKey: queryKeys.gears.byType(gearType),
        queryFn: ({ signal }: { signal: AbortSignal }) => fetchGearsByType(gearType, signal),
        enabled: auth.isAuthenticated,
        staleTime: 5 * 60_000,
      })),
    ),
    combine: (results): ActivityGearOptions => ({
      gearsByType: Object.fromEntries(
        toValue(gearTypes).flatMap((gearType, index) => {
          const gears = results[index]?.data
          return gears ? [[gearType, gears]] : []
        }),
      ),
      isPending: results.some((result) => result.isPending),
      isError: results.some((result) => result.isError),
      refetch: () => {
        for (const result of results) {
          void result.refetch()
        }
      },
    }),
  })
}

/**
 * Marks everything derived from activity rows stale: the lists and feeds, the
 * summaries and stats, the name search and the type filters.
 *
 * @param client - The active query client.
 */
function invalidateActivityAggregates(client: QueryClient): void {
  void invalidateActivityData(client, ACTIVITY_ROW_INDEPENDENT_KEYS)
}

/**
 * Marks every gear's totals and activity rows stale, since they depend on which
 * activities carry the gear. Stale rather than refetched: the gear card on the
 * activity page switches to the new gear (or goes away) on its own, and anything
 * that shows the old gear later refetches on mount.
 *
 * @param client - The active query client.
 */
function invalidateGearUsage(client: QueryClient): void {
  const refetchType = 'none'
  void client.invalidateQueries({ queryKey: queryKeys.gears.details(), refetchType })
  void client.invalidateQueries({ queryKey: queryKeys.gears.activitiesLists(), refetchType })
}

/**
 * Refetches one activity's detail only, so a save refused as stale (412) replaces
 * the copy the user was editing with the current one.
 *
 * @param client - The active query client.
 * @param id - The activity whose cached copy can no longer be trusted.
 */
function refetchActivity(client: QueryClient, id: string): void {
  void client.invalidateQueries({ queryKey: queryKeys.activities.detail(id), exact: true })
}

/**
 * Replaces (or clears, with `gearIds: []`) the gear associated with an activity.
 * On success it writes the returned activity straight into the detail cache;
 * on settle it marks the activity-derived data and the gear totals stale. The
 * activity's sub-resources are left alone, and a failed save refetches only the
 * activity itself.
 *
 * @returns The TanStack mutation for updating an activity's gear.
 */
export function useSetActivityGearMutation() {
  const client = useQueryClient()

  return useMutation<Activity, Error, { activity: Activity; gearIds: string[] }>({
    mutationFn: ({ activity, gearIds }) => setActivityGear(activity, gearIds),
    onSuccess: (updated) => {
      client.setQueryData(queryKeys.activities.detail(updated.id), updated)
    },
    onError: (_error, { activity }) => refetchActivity(client, activity.id),
    onSettled: () => {
      invalidateActivityAggregates(client)
      invalidateGearUsage(client)
    },
  })
}

/**
 * The unit system to present an activity in: the authenticated user's
 * preference, or the instance default (public server settings) for anonymous
 * public viewers. Shares the
 * `public.serverSettings` query key so it reuses any warm cache.
 *
 * @returns A reactive unit system.
 */
export function useDisplayUnits(): ComputedRef<Units> {
  const { isAuthenticated } = storeToRefs(useAuthStore())
  const { data: currentUser } = useCurrentUser()

  const publicSettings = useQuery({
    queryKey: queryKeys.public.serverSettings(),
    queryFn: fetchPublicServerSettings,
    placeholderData: DEFAULT_PUBLIC_SERVER_SETTINGS,
    staleTime: 5 * 60_000,
    // Only public viewers need the instance default; authenticated viewers read
    // their own preference.
    enabled: computed(() => !isAuthenticated.value),
  })

  return computed<Units>(() => {
    if (isAuthenticated.value) {
      return currentUser.value?.units ?? 'metric'
    }
    return publicSettings.data.value?.units ?? 'metric'
  })
}

/**
 * Deletes an activity. On success it drops the activity, its sub-resources and, for a
 * multisport activity, its legs from the cache instead of refetching them (the detail view is still mounted
 * until the caller navigates away, and would otherwise request an activity that
 * no longer exists); on settle it marks the lists, aggregates and gear totals
 * stale so they drop the removed activity.
 *
 * @returns The TanStack mutation for deleting an activity.
 */
export function useDeleteActivityMutation() {
  const client = useQueryClient()

  return useMutation<void, Error, { id: string; version: number }>({
    mutationFn: ({ id, version }) => deleteActivity(id, version),
    onSuccess: (_data, { id }) => {
      // Deleting a multisport activity deletes its legs; the legs query sits under the detail key.
      const legs = client.getQueryData<ActivitySummary[]>(queryKeys.activities.legs(id)) ?? []
      for (const activityId of [id, ...legs.map((leg) => leg.id)]) {
        client.removeQueries({ queryKey: queryKeys.activities.detail(activityId) })
        client.removeQueries({ queryKey: queryKeys.activities.activityBestEfforts(activityId) })
        client.removeQueries({ queryKey: queryKeys.activities.media(activityId) })
      }
      unpinActivity(id)
    },
    onError: (_error, { id }) => refetchActivity(client, id),
    onSettled: () => {
      invalidateActivityAggregates(client)
      invalidateGearUsage(client)
    },
  })
}

/**
 * Trims an activity to a stretch of its recording, or clears a trim. The server recomputes the
 * activity from the samples it keeps, so on success the returned activity replaces the cached one
 * and on settle its streams and laps are refetched: both are read through the window the trim wrote.
 * Distance and duration change too, so the lists, aggregates and gear totals go stale.
 *
 * @returns The TanStack mutation for trimming an activity.
 */
export function useTrimActivityMutation() {
  const client = useQueryClient()

  return useMutation<Activity, Error, { activity: Activity; window: TrimWindow | null }>({
    mutationFn: ({ activity, window }) => trimActivity(activity, window),
    onSuccess: (trimmed) => client.setQueryData(queryKeys.activities.detail(trimmed.id), trimmed),
    onError: (_error, { activity }) => refetchActivity(client, activity.id),
    onSettled: (_data, _error, { activity }) =>
      Promise.all([
        client.invalidateQueries({ queryKey: queryKeys.activities.streams(activity.id) }),
        client.invalidateQueries({ queryKey: queryKeys.activities.laps(activity.id) }),
        // A preview reads the activity's own values and laps to cut them to a stretch, so every answer
        // about this activity was computed from the row as it stood before the cut.
        client.invalidateQueries({ queryKey: queryKeys.activities.trimPreviews(activity.id) }),
      ]).then(() => {
        invalidateActivityAggregates(client)
        invalidateGearUsage(client)
      }),
  })
}

/**
 * What an activity would say about itself if it kept the stretch an open trim strip is drafting, so the
 * metric tiles read the cut rather than the recording while a handle is being moved.
 *
 * The figures come from the server, which computes them the way the trim will store them; nothing the
 * client could work out from the served samples would agree with the result, since the trim re-runs the
 * whole analysis of the kept samples — pause detection, elevation smoothing, the calorie estimate. The
 * question is asked about a value that has stopped changing, so a drag makes one request rather than
 * one per pixel; {@link skipToken} keeps it from being asked at all while no stretch is drafted, and a
 * superseded request is aborted rather than left to answer late.
 *
 * @param id - Reactive activity id.
 * @param window - The stretch being drafted, in offsets from the recording's start, already settled;
 *   `null` while the strip drafts nothing.
 * @returns The TanStack query result for the drafted stretch's figures.
 */
export function useTrimPreviewQuery(
  id: MaybeRefOrGetter<string | null>,
  window: Ref<TrimWindow | null>,
) {
  return useQuery({
    queryKey: computed(() => {
      const activityId = resolveId(id)
      const settled = window.value
      return settled === null || activityId === ''
        ? queryKeys.activities.trimPreviews(activityId)
        : queryKeys.activities.trimPreview(activityId, settled.startMs, settled.endMs)
    }),
    queryFn: computed(() => {
      const activityId = resolveId(id)
      const settled = window.value
      return settled === null || activityId === ''
        ? skipToken
        : ({ signal }) => fetchTrimPreview(activityId, settled, signal)
    }),
    // The tiles hold the previous stretch's figures while the next one is on its way, so a drag moves
    // numbers rather than blanking them out between questions.
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })
}

/**
 * The photos attached to an activity, empty while it hides them from the viewer.
 * Authenticated-only (there is no public media endpoint), gated on a valid id.
 *
 * @param id - Reactive activity id.
 * @returns The TanStack query result for the activity's media.
 */
export function useActivityMediaQuery(id: MaybeRefOrGetter<string | null>) {
  const auth = useAuthStore()

  return useQuery<ActivityMedia[]>({
    queryKey: computed(() => queryKeys.activities.media(resolveId(id))),
    queryFn: ({ signal }) =>
      fetchActivityMedia(resolveId(id), { authenticated: auth.isAuthenticated, signal }),
    enabled: computed(() => resolveId(id) !== ''),
    staleTime: 5 * 60_000,
  })
}

/**
 * Uploads an image to an activity. On settle it invalidates that activity's
 * media query so the gallery refetches and shows the new photo.
 *
 * @param id - Reactive activity id.
 * @returns The TanStack mutation for uploading activity media.
 */
export function useUploadActivityMediaMutation(id: MaybeRefOrGetter<string | null>) {
  const client = useQueryClient()

  return useMutation<ActivityMedia, Error, File>({
    mutationFn: (file) => uploadActivityMedia(resolveId(id), file),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: queryKeys.activities.media(resolveId(id)) })
    },
  })
}

/**
 * Deletes one photo from an activity. On settle it invalidates that activity's
 * media query so the gallery drops the removed photo.
 *
 * @param id - Reactive activity id (for cache invalidation).
 * @returns The TanStack mutation for deleting activity media.
 */
export function useDeleteActivityMediaMutation(id: MaybeRefOrGetter<string | null>) {
  const client = useQueryClient()

  return useMutation<void, Error, string>({
    // The delete route is nested under the activity, so the id the composable
    // already tracks for cache invalidation is now part of the request path.
    mutationFn: (mediaId) => deleteActivityMedia(resolveId(id), mediaId),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: queryKeys.activities.media(resolveId(id)) })
    },
  })
}

/**
 * Applies a full edit to an activity. On success it writes the updated activity
 * into the detail cache; on settle it marks the lists and aggregates stale so
 * they reflect the new name/type/visibility. The activity's sub-resources are
 * left alone, and a failed save (e.g. a stale version) refetches only the
 * activity itself.
 *
 * @returns The TanStack mutation for editing an activity.
 */
export function useEditActivityMutation() {
  const client = useQueryClient()

  return useMutation<Activity, Error, { id: string; input: ActivityEditInput; version: number }>({
    mutationFn: ({ id, input, version }) => editActivity(id, input, version),
    onSuccess: (updated) => {
      client.setQueryData(queryKeys.activities.detail(updated.id), updated)
      // A multisport activity's privacy is copied to its legs, and a leg's type is its tab's label.
      const legsKey = queryKeys.activities.legs(updated.parentActivityId ?? updated.id)
      if (activityTypeIsMultisport(updated.activityType)) {
        for (const leg of client.getQueryData<ActivitySummary[]>(legsKey) ?? []) {
          void client.invalidateQueries({ queryKey: queryKeys.activities.detail(leg.id) })
        }
      }
      void client.invalidateQueries({ queryKey: legsKey })
    },
    onError: (_error, { id }) => refetchActivity(client, id),
    onSettled: () => invalidateActivityAggregates(client),
  })
}

/**
 * Creates an activity from what the athlete entered by hand. On settle it marks everything derived from
 * activity rows stale, so the new activity reaches the feeds, lists, stats and calendar, along with the
 * goal results that count it and the gear totals of the gear it was given. An activity's own detail and
 * the owners' identities cannot have changed and keep their cache.
 *
 * @returns The TanStack mutation; it resolves with the created activity.
 */
export function useCreateManualActivityMutation() {
  return useInvalidatingMutation<Activity, ManualActivityInput>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: (input) => createManualActivity(input),
    excludeKeys: ACTIVITY_ROW_INDEPENDENT_KEYS,
    alsoInvalidate: [
      queryKeys.goals.results(),
      queryKeys.gears.details(),
      queryKeys.gears.activitiesLists(),
    ],
  })
}

/** A file the owner downloads from an activity: its original, or the activity written as a format. */
export type ActivityFileDownload = 'original' | ActivityExportFormat

/**
 * Download mutation for an activity's files. Resolves with the file; the caller saves it (e.g. via
 * `downloadBlob`). Modelled as a mutation for the in-flight and error state only: it changes no
 * server state.
 *
 * @returns The TanStack mutation that produces the file.
 */
export function useDownloadActivityFileMutation() {
  const client = useQueryClient()
  return useMutation<Blob, Error, { id: string; file: ActivityFileDownload }>({
    mutationFn: ({ id, file }) =>
      file === 'original' ? downloadActivityFile(id) : exportActivityFile(id, file),
    onError: (error, { id }) => {
      // The file is recorded but its bytes are gone from storage: stop offering it to download.
      if (isOriginalFileMissing(error)) {
        client.setQueryData(queryKeys.activities.originalFile(id), null)
      }
    },
  })
}

/**
 * Whether a download failed because the activity's original file is recorded but gone from the
 * server's storage.
 *
 * @param error - What the download threw.
 * @returns `true` for the `original-file-missing` problem.
 */
export function isOriginalFileMissing(error: unknown): boolean {
  return isProblem(error, 'original-file-missing')
}

/**
 * Fetches an activity's missing original file from Garmin Connect again, following the job until
 * it finishes, then refreshes every activity view: the activity has its file, or it is now a leg of
 * a new multisport activity.
 *
 * @returns The TanStack mutation; it resolves with the activity read again (`null` when it is gone).
 */
export function useRefetchActivityFileMutation() {
  const client = useQueryClient()
  return useMutation<Activity | null, Error, string>({
    mutationFn: (id) => refetchActivityFileFromGarmin(id),
    onSuccess: () => invalidateActivityData(client),
  })
}
