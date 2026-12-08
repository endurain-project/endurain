import { computed, type MaybeRefOrGetter, toValue } from 'vue'
import { storeToRefs } from 'pinia'
import {
  type InfiniteData,
  type QueryClient,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/vue-query'

import type {
  Activity,
  ActivitiesPage,
  ActivityFeedSlice,
  ActivitySocial,
  ActivitySummary,
} from '@/features/activities/types'
import type {
  ActivityComment,
  CommentSlice,
  Kudos,
  KudosSlice,
} from '@/features/activitySocial/types'

import { isProblem } from '@/services/problems'
import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  deleteComment,
  fetchComments,
  fetchKudos,
  giveKudos,
  postComment,
  removeKudos,
} from '@/features/activitySocial/services/activitySocial'

/** The `viewerKudosId` an optimistic give carries until the server answers with the real id. */
export const PENDING_KUDOS_ID = 'pending'

/**
 * Every shape a cached copy of an activity can have: the detail query's activity, an infinite feed,
 * the week browser's list and a user's activity page.
 */
type CachedActivities =
  Activity | InfiniteData<ActivityFeedSlice> | ActivitySummary[] | ActivitiesPage | null

/** Snapshot of every cached copy of activities, captured before an optimistic update. */
export type ActivitySocialSnapshot = [readonly unknown[], CachedActivities | undefined][]

/**
 * Whether a kudos error means the viewer's kudos already exists on the server. The UI refreshes
 * silently in that case rather than showing an error.
 *
 * @param error - The error a kudos mutation rejected with.
 * @returns True for a `conflict` problem.
 */
export function isKudosConflict(error: unknown): boolean {
  return isProblem(error, 'conflict')
}

/**
 * Returns a copy of a cached value with the social summary of one activity replaced, handling
 * every cached shape. Activities without a social summary are left alone. Pure and immutable.
 *
 * @param data - The cached value, or `undefined` for an unpopulated query.
 * @param activityId - The activity whose summary changes.
 * @param change - Computes the new social summary from the current one.
 * @returns The updated value, or `data` itself when nothing was cached.
 */
export function updateActivitySocialInCache(
  data: CachedActivities | undefined,
  activityId: string,
  change: (social: ActivitySocial) => ActivitySocial,
): CachedActivities | undefined {
  if (!data) {
    return data
  }
  const update = <T extends ActivitySummary>(activity: T): T =>
    activity.id === activityId && activity.social
      ? { ...activity, social: change(activity.social) }
      : activity
  if (Array.isArray(data)) {
    return data.map(update)
  }
  if ('pages' in data) {
    return {
      ...data,
      pages: data.pages.map((slice) => ({ ...slice, items: slice.items.map(update) })),
    }
  }
  if ('records' in data) {
    return { ...data, records: data.records.map(update) }
  }
  return update(data)
}

/**
 * The social summary after the viewer gave kudos.
 *
 * @param kudosId - The id the viewer's kudos carries.
 * @returns A change that adds one kudos and records the viewer's own.
 */
export function withKudosGiven(kudosId: string): (social: ActivitySocial) => ActivitySocial {
  return (social) => ({ ...social, kudosCount: social.kudosCount + 1, viewerKudosId: kudosId })
}

/**
 * The social summary after the viewer took their kudos back.
 *
 * @param social - The current summary.
 * @returns The summary with one kudos fewer and no viewer kudos.
 */
export function withKudosRemoved(social: ActivitySocial): ActivitySocial {
  return { ...social, kudosCount: Math.max(0, social.kudosCount - 1), viewerKudosId: null }
}

/**
 * The social summary with its comment count moved.
 *
 * @param delta - The change to the count, e.g. `1` for a posted comment and `-1` for a deleted one.
 * @returns A change that adds the delta to the comment count, never below zero.
 */
export function withCommentCountChanged(delta: number): (social: ActivitySocial) => ActivitySocial {
  return (social) => ({ ...social, commentCount: Math.max(0, social.commentCount + delta) })
}

/**
 * Applies a social change to one activity in every cached copy (the detail and every list) and
 * returns a snapshot for rollback. Cancels nothing; the caller cancels in-flight reads first.
 *
 * @param client - The active query client.
 * @param activityId - The activity whose summary changes.
 * @param change - Computes the new social summary from the current one.
 * @returns The cached copies as they were before the update.
 */
export function applyActivitySocialChange(
  client: QueryClient,
  activityId: string,
  change: (social: ActivitySocial) => ActivitySocial,
): ActivitySocialSnapshot {
  const detailFilter = { queryKey: queryKeys.activities.detail(activityId), exact: true }
  const listsFilter = { queryKey: queryKeys.activities.lists() }
  const snapshot = [
    ...client.getQueriesData<CachedActivities>(detailFilter),
    ...client.getQueriesData<CachedActivities>(listsFilter),
  ]
  const apply = (data: CachedActivities | undefined) =>
    updateActivitySocialInCache(data, activityId, change)
  client.setQueriesData<CachedActivities>(detailFilter, apply)
  client.setQueriesData<CachedActivities>(listsFilter, apply)
  return snapshot
}

/**
 * Restores the cached copies of activities from a snapshot taken by {@link applyActivitySocialChange}.
 *
 * @param client - The active query client.
 * @param snapshot - The snapshot to restore.
 */
export function restoreActivitySocial(client: QueryClient, snapshot: ActivitySocialSnapshot): void {
  for (const [key, data] of snapshot) {
    client.setQueryData(key, data)
  }
}

/**
 * The people who gave kudos to an activity, newest first, loaded a slice at a time. Meant for the
 * givers dialog, so it loads only while `enabled` is true. A slice can be short or empty while more
 * remain: keep loading while `hasNextPage` is true.
 *
 * @param activityId - Reactive activity id.
 * @param enabled - Reactive gate, e.g. "the dialog is open", ANDed with the auth gate.
 * @returns The TanStack infinite-query result; each page is a {@link KudosSlice}.
 */
export function useKudosQuery(
  activityId: MaybeRefOrGetter<string>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useInfiniteQuery({
    queryKey: computed(() => queryKeys.activities.kudos(toValue(activityId))),
    queryFn: ({ pageParam, signal }) => fetchKudos(toValue(activityId), pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (lastSlice: KudosSlice) => lastSlice.nextCursor ?? undefined,
    enabled: computed(
      () => toValue(enabled) && isAuthenticated.value && toValue(activityId) !== '',
    ),
  })
}

/**
 * The comments on an activity, newest first, loaded a slice at a time. A slice can be short or
 * empty while more remain: keep loading while `hasNextPage` is true.
 *
 * @param activityId - Reactive activity id.
 * @returns The TanStack infinite-query result; each page is a {@link CommentSlice}.
 */
export function useCommentsQuery(activityId: MaybeRefOrGetter<string>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useInfiniteQuery({
    queryKey: computed(() => queryKeys.activities.comments(toValue(activityId))),
    queryFn: ({ pageParam, signal }) => fetchComments(toValue(activityId), pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (lastSlice: CommentSlice) => lastSlice.nextCursor ?? undefined,
    enabled: computed(() => isAuthenticated.value && toValue(activityId) !== ''),
  })
}

/**
 * Variables of {@link useToggleKudosMutation}.
 *
 * @property activityId - The activity.
 * @property kudosId - The viewer's kudos to take back, or `null` to give kudos.
 */
export interface ToggleKudosInput {
  activityId: string
  kudosId: string | null
}

/**
 * Gives kudos, or takes the viewer's back when `kudosId` is set. The cached copies of the activity
 * update at once (a give carries {@link PENDING_KUDOS_ID} until the server answers, then the real
 * id), roll back on failure and refresh from the server when settled. A `conflict` (the kudos
 * already exists) also refreshes the lists; the error is still thrown, so check it with
 * {@link isKudosConflict} to stay silent. Raises no toast: the view decides. The caller should
 * disable the control while the mutation is pending, because a take-back needs the real id.
 *
 * @returns The TanStack mutation; resolves to the new kudos on a give and `null` on a take-back.
 */
export function useToggleKudosMutation() {
  const client = useQueryClient()

  return useMutation<Kudos | null, Error, ToggleKudosInput, ActivitySocialSnapshot>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: async ({ activityId, kudosId }) => {
      if (kudosId === null) {
        return giveKudos(activityId)
      }
      await removeKudos(activityId, kudosId)
      return null
    },
    onMutate: async ({ activityId, kudosId }) => {
      await client.cancelQueries({ queryKey: queryKeys.activities.detail(activityId), exact: true })
      await client.cancelQueries({ queryKey: queryKeys.activities.lists() })
      return applyActivitySocialChange(
        client,
        activityId,
        kudosId === null ? withKudosGiven(PENDING_KUDOS_ID) : withKudosRemoved,
      )
    },
    onSuccess: (kudos, { activityId }) => {
      if (kudos) {
        applyActivitySocialChange(client, activityId, (social) => ({
          ...social,
          viewerKudosId: kudos.id,
        }))
      }
    },
    onError: (error, { activityId }, snapshot) => {
      if (snapshot) {
        restoreActivitySocial(client, snapshot)
      }
      if (isKudosConflict(error)) {
        void client.invalidateQueries({ queryKey: queryKeys.activities.lists() })
        void client.invalidateQueries({
          queryKey: queryKeys.activities.detail(activityId),
          exact: true,
        })
      }
    },
    onSettled: (_data, _error, { activityId }) => {
      void client.invalidateQueries({ queryKey: queryKeys.activities.kudos(activityId) })
      void client.invalidateQueries({
        queryKey: queryKeys.activities.detail(activityId),
        exact: true,
      })
    },
  })
}

/**
 * Posts a comment. Not optimistic: on success the comments list refetches and the cached comment
 * count goes up by one. A `conflict` error means the viewer reached the per-activity comment
 * limit. Raises no toast: the view decides.
 *
 * @param activityId - The activity commented on.
 * @returns The TanStack mutation; the variable is the comment body and it resolves to the new comment.
 */
export function usePostCommentMutation(activityId: MaybeRefOrGetter<string>) {
  const client = useQueryClient()

  return useMutation<ActivityComment, Error, string>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: (body) => postComment(toValue(activityId), body),
    onSuccess: () => {
      const id = toValue(activityId)
      applyActivitySocialChange(client, id, withCommentCountChanged(1))
      void client.invalidateQueries({ queryKey: queryKeys.activities.comments(id) })
    },
  })
}

/**
 * Deletes a comment. Not optimistic: on success the comments list refetches and the cached comment
 * count goes down by one. Raises no toast: the view decides.
 *
 * @param activityId - The activity the comment is on.
 * @returns The TanStack mutation; the variable is the comment id.
 */
export function useDeleteCommentMutation(activityId: MaybeRefOrGetter<string>) {
  const client = useQueryClient()

  return useMutation<void, Error, string>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: (commentId) => deleteComment(toValue(activityId), commentId),
    onSuccess: () => {
      const id = toValue(activityId)
      applyActivitySocialChange(client, id, withCommentCountChanged(-1))
      void client.invalidateQueries({ queryKey: queryKeys.activities.comments(id) })
    },
  })
}
