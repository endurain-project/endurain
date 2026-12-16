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
  Like,
  LikeSlice,
  UserActivityComment,
  UserActivityCommentSlice,
} from '@/features/activitySocial/types'
import type { StepUpInput } from '@/features/security/types'

import { isProblem } from '@/services/problems'
import { queryKeys } from '@/services/queryKeys'
import { useAuthStore } from '@/features/auth/stores/auth'
import {
  deleteComment,
  deleteUserActivityComment,
  fetchComments,
  fetchLikes,
  fetchUserActivityComments,
  likeActivity,
  postComment,
  unlikeActivity,
} from '@/features/activitySocial/services/activitySocial'

/** The `viewerLikeId` an optimistic like carries until the server answers with the real id. */
export const PENDING_LIKE_ID = 'pending'

/**
 * Every shape a cached copy of an activity can have: the detail query's activity, an infinite feed,
 * the week browser's list and a user's activity page.
 */
type CachedActivities =
  Activity | InfiniteData<ActivityFeedSlice> | ActivitySummary[] | ActivitiesPage | null

/** The social summary one activity had in each cached copy holding it, captured before an optimistic update. */
export type ActivitySocialSnapshot = [readonly unknown[], ActivitySocial][]

/**
 * Whether a like error means the viewer's like already exists on the server. The UI refreshes
 * silently in that case rather than showing an error.
 *
 * @param error - The error a like mutation rejected with.
 * @returns True for a `conflict` problem.
 */
export function isLikeConflict(error: unknown): boolean {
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
 * The social summary after the viewer liked the activity.
 *
 * @param likeId - The id the viewer's like carries.
 * @returns A change that adds one like and records the viewer's own.
 */
export function withLikeAdded(likeId: string): (social: ActivitySocial) => ActivitySocial {
  return (social) => ({ ...social, likeCount: social.likeCount + 1, viewerLikeId: likeId })
}

/**
 * The social summary after the viewer removed their like.
 *
 * @param social - The current summary.
 * @returns The summary with one like fewer and no viewer like.
 */
export function withLikeRemoved(social: ActivitySocial): ActivitySocial {
  return { ...social, likeCount: Math.max(0, social.likeCount - 1), viewerLikeId: null }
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
 * @returns The activity's social summary in each cached copy as it was before the update.
 */
export function applyActivitySocialChange(
  client: QueryClient,
  activityId: string,
  change: (social: ActivitySocial) => ActivitySocial,
): ActivitySocialSnapshot {
  const detailFilter = { queryKey: queryKeys.activities.detail(activityId), exact: true }
  const listsFilter = { queryKey: queryKeys.activities.lists() }
  const snapshot: ActivitySocialSnapshot = []
  for (const [key, data] of [
    ...client.getQueriesData<CachedActivities>(detailFilter),
    ...client.getQueriesData<CachedActivities>(listsFilter),
  ]) {
    // Walks the cached value as the update does, only to read the summary it holds.
    updateActivitySocialInCache(data, activityId, (social) => {
      snapshot.push([key, social])
      return social
    })
  }
  const apply = (data: CachedActivities | undefined) =>
    updateActivitySocialInCache(data, activityId, change)
  client.setQueriesData<CachedActivities>(detailFilter, apply)
  client.setQueriesData<CachedActivities>(listsFilter, apply)
  return snapshot
}

/**
 * Restores one activity's social summary in the cached copies of a snapshot taken by
 * {@link applyActivitySocialChange}. Every other activity in those copies keeps its current summary.
 *
 * @param client - The active query client.
 * @param activityId - The activity the snapshot was taken for.
 * @param snapshot - The snapshot to restore.
 */
export function restoreActivitySocial(
  client: QueryClient,
  activityId: string,
  snapshot: ActivitySocialSnapshot,
): void {
  for (const [key, social] of snapshot) {
    client.setQueryData<CachedActivities>(key, (data) =>
      updateActivitySocialInCache(data, activityId, () => social),
    )
  }
}

/**
 * The people who liked an activity, newest first, loaded a slice at a time. Meant for the
 * likers dialog, so it loads only while `enabled` is true. A slice can be short or empty while more
 * remain: keep loading while `hasNextPage` is true.
 *
 * @param activityId - Reactive activity id.
 * @param enabled - Reactive gate, e.g. "the dialog is open", ANDed with the auth gate.
 * @returns The TanStack infinite-query result; each page is a {@link LikeSlice}.
 */
export function useLikesQuery(
  activityId: MaybeRefOrGetter<string>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useInfiniteQuery({
    queryKey: computed(() => queryKeys.activities.likes(toValue(activityId))),
    queryFn: ({ pageParam, signal }) => fetchLikes(toValue(activityId), pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (lastSlice: LikeSlice) => lastSlice.nextCursor ?? undefined,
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
 * Variables of {@link useToggleLikeMutation}.
 *
 * @property activityId - The activity.
 * @property likeId - The viewer's like to remove, or `null` to add one.
 */
export interface ToggleLikeInput {
  activityId: string
  likeId: string | null
}

/**
 * Adds a like, or removes the viewer's when `likeId` is set. The cached copies of the activity
 * update at once (a like carries {@link PENDING_LIKE_ID} until the server answers, then the real
 * id) and roll back on failure. Once settled, the detail, the likers and the lists refetch: only
 * the server knows the recent likers the lists show, and after a failure the cached state may be
 * stale (a `conflict` means the like already exists, a 404 that it is gone). The lists refetch only
 * once no other like is pending, as a refetch that lands before that like reaches the server would
 * overwrite what it shows. The error is still
 * thrown, so check it with {@link isLikeConflict} to stay silent. Raises no toast: the view
 * decides. The caller should disable the control while the mutation is pending, because an unlike
 * needs the real id.
 *
 * @returns The TanStack mutation; resolves to the new like when liking and `null` when unliking.
 */
export function useToggleLikeMutation() {
  const client = useQueryClient()

  return useMutation<Like | null, Error, ToggleLikeInput, ActivitySocialSnapshot>({
    mutationKey: queryKeys.activities.toggleLike(),
    mutationFn: async ({ activityId, likeId }) => {
      if (likeId === null) {
        return likeActivity(activityId)
      }
      await unlikeActivity(activityId, likeId)
      return null
    },
    onMutate: async ({ activityId, likeId }) => {
      await client.cancelQueries({ queryKey: queryKeys.activities.detail(activityId), exact: true })
      await client.cancelQueries({ queryKey: queryKeys.activities.lists() })
      return applyActivitySocialChange(
        client,
        activityId,
        likeId === null ? withLikeAdded(PENDING_LIKE_ID) : withLikeRemoved,
      )
    },
    onSuccess: (likes, { activityId }) => {
      if (likes) {
        applyActivitySocialChange(client, activityId, (social) => ({
          ...social,
          viewerLikeId: likes.id,
        }))
      }
    },
    onError: (_error, { activityId }, snapshot) => {
      if (snapshot) {
        restoreActivitySocial(client, activityId, snapshot)
      }
    },
    onSettled: (_data, _error, { activityId }) => {
      // This like is still counted as pending while it settles.
      if (client.isMutating({ mutationKey: queryKeys.activities.toggleLike() }) === 1) {
        void client.invalidateQueries({ queryKey: queryKeys.activities.lists() })
      }
      void client.invalidateQueries({ queryKey: queryKeys.activities.likes(activityId) })
      void client.invalidateQueries({
        queryKey: queryKeys.activities.detail(activityId),
        exact: true,
      })
    },
  })
}

/**
 * Variables of {@link usePostCommentMutation}.
 *
 * @property activityId - The activity commented on.
 * @property body - The comment text.
 */
export interface PostCommentInput {
  activityId: string
  body: string
}

/**
 * Posts a comment. Not optimistic: on success the comments list and the detail refetch and the
 * cached comment count goes up by one meanwhile. A `conflict` error means the viewer reached the per-activity comment
 * limit. Raises no toast: the view decides.
 *
 * @returns The TanStack mutation; it resolves to the new comment.
 */
export function usePostCommentMutation() {
  const client = useQueryClient()

  return useMutation<ActivityComment, Error, PostCommentInput>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: ({ activityId, body }) => postComment(activityId, body),
    onSuccess: (_comment, { activityId }) => {
      applyActivitySocialChange(client, activityId, withCommentCountChanged(1))
      void client.invalidateQueries({ queryKey: queryKeys.activities.comments(activityId) })
      void client.invalidateQueries({
        queryKey: queryKeys.activities.detail(activityId),
        exact: true,
      })
    },
  })
}

/**
 * Variables of {@link useDeleteCommentMutation}.
 *
 * @property activityId - The activity the comment is on.
 * @property commentId - The comment to delete.
 */
export interface DeleteCommentInput {
  activityId: string
  commentId: string
}

/**
 * Deletes a comment. Not optimistic: on success the comments list and the detail refetch and the
 * cached comment count goes down by one meanwhile. On failure (e.g. already deleted) they refetch too. Raises no toast: the view decides.
 *
 * @returns The TanStack mutation.
 */
export function useDeleteCommentMutation() {
  const client = useQueryClient()

  return useMutation<void, Error, DeleteCommentInput>({
    mutationKey: queryKeys.activities.all(),
    mutationFn: ({ activityId, commentId }) => deleteComment(activityId, commentId),
    onSuccess: (_data, { activityId }) => {
      applyActivitySocialChange(client, activityId, withCommentCountChanged(-1))
    },
    onSettled: (_data, _error, { activityId }) => {
      void client.invalidateQueries({ queryKey: queryKeys.activities.comments(activityId) })
      void client.invalidateQueries({
        queryKey: queryKeys.activities.detail(activityId),
        exact: true,
      })
    },
  })
}

/**
 * The comments a user wrote on any activity, newest first, loaded a slice at a time (admin). A
 * slice can be short or empty while more remain: keep loading while `hasNextPage` is true.
 *
 * @param userId - Reactive id of the comments' author.
 * @returns The TanStack infinite-query result; each page is a {@link UserActivityCommentSlice}.
 */
export function useUserActivityCommentsQuery(userId: MaybeRefOrGetter<string>) {
  const { isAuthenticated } = storeToRefs(useAuthStore())

  return useInfiniteQuery({
    queryKey: computed(() => queryKeys.users.activityComments(toValue(userId))),
    queryFn: ({ pageParam, signal }) =>
      fetchUserActivityComments(toValue(userId), pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (lastSlice: UserActivityCommentSlice) => lastSlice.nextCursor ?? undefined,
    enabled: computed(() => isAuthenticated.value && toValue(userId) !== ''),
  })
}

/**
 * Deletes a comment a user wrote (admin). On success or failure the user's comment list refetches,
 * and on success so do the comment list and detail of the activity it was on, and the activity
 * lists. Raises no toast: the view decides.
 *
 * @param userId - The comments' author.
 * @returns The TanStack mutation; the variable is the comment to delete with the administrator's
 *   step-up.
 */
export function useDeleteUserActivityCommentMutation(userId: MaybeRefOrGetter<string>) {
  const client = useQueryClient()

  return useMutation<void, Error, { comment: UserActivityComment; stepUp: StepUpInput }>({
    mutationFn: ({ comment, stepUp }) =>
      deleteUserActivityComment(toValue(userId), comment.id, stepUp),
    onSuccess: (_data, { comment }) => {
      void client.invalidateQueries({ queryKey: queryKeys.activities.comments(comment.activityId) })
      void client.invalidateQueries({
        queryKey: queryKeys.activities.detail(comment.activityId),
        exact: true,
      })
      void client.invalidateQueries({ queryKey: queryKeys.activities.lists() })
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: queryKeys.users.activityComments(toValue(userId)) })
    },
  })
}
