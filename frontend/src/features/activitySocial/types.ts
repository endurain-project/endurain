import type { PublicUser } from '@/features/users/types'
import type { Schemas } from '@/types'

/** Raw like payload as returned by the backend. */
export type LikeDto = Schemas['ActivityLikeRead']

/** Raw comment payload as returned by the backend. */
export type CommentDto = Schemas['ActivityCommentRead']

/** One raw page of an activity's likes. */
export type LikePageDto = Schemas['ActivityLikePage']

/** Raw comment of a user as the admin listing returns it. */
export type UserActivityCommentDto = Schemas['UserActivityCommentRead']

/** One raw page of the comments a user wrote. */
export type UserActivityCommentPageDto = Schemas['UserActivityCommentPage']

/** One raw page of an activity's comments. */
export type CommentPageDto = Schemas['ActivityCommentPage']

/**
 * A like on an activity.
 *
 * @property id - The like id.
 * @property activityId - The activity the like is on.
 * @property userId - The user who liked.
 * @property createdAt - ISO timestamp of when it was added.
 */
export interface Like {
  id: string
  activityId: string
  userId: string
  createdAt: string
}

/**
 * A comment on an activity. The body is plain text and never edited.
 *
 * @property id - The comment id.
 * @property activityId - The activity the comment is on.
 * @property userId - The comment's author.
 * @property body - The comment text, as written.
 * @property createdAt - ISO timestamp of when it was left.
 * @property isDeletable - Whether the viewer may delete it (the author or the activity's owner).
 */
export interface ActivityComment {
  id: string
  activityId: string
  userId: string
  body: string
  createdAt: string
  isDeletable: boolean
}

/**
 * One slice of an activity's likes, newest first. A slice can be short or empty while `nextCursor`
 * is set, so a reader keeps loading until `nextCursor` is `null`.
 *
 * @property items - The likes on this slice.
 * @property nextCursor - The cursor of the next slice, or `null` on the last one.
 * @property users - The liker of each like by user id; `null` for a user the server left out.
 */
export interface LikeSlice {
  items: Like[]
  nextCursor: string | null
  users: Map<string, PublicUser | null>
}

/**
 * One slice of an activity's comments, newest first. A slice can be short or empty while
 * `nextCursor` is set, so a reader keeps loading until `nextCursor` is `null`.
 *
 * @property items - The comments on this slice.
 * @property nextCursor - The cursor of the next slice, or `null` on the last one.
 * @property users - The author of each comment by user id; `null` for a user the server left out.
 */
export interface CommentSlice {
  items: ActivityComment[]
  nextCursor: string | null
  users: Map<string, PublicUser | null>
}

/**
 * A comment a user wrote, on any activity, as the admin listing shows it.
 *
 * @property id - The comment id.
 * @property activityId - The activity the comment is on.
 * @property userId - The comment's author.
 * @property body - The comment text, as written.
 * @property createdAt - ISO timestamp of when it was left.
 */
export interface UserActivityComment {
  id: string
  activityId: string
  userId: string
  body: string
  createdAt: string
}

/**
 * One slice of the comments a user wrote, newest first. A slice can be short or empty while
 * `nextCursor` is set, so a reader keeps loading until `nextCursor` is `null`.
 *
 * @property items - The comments on this slice.
 * @property nextCursor - The cursor of the next slice, or `null` on the last one.
 */
export interface UserActivityCommentSlice {
  items: UserActivityComment[]
  nextCursor: string | null
}
