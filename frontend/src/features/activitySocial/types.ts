import type { PublicUser } from '@/features/users/types'
import type { Schemas } from '@/types'

/** Raw kudos payload as returned by the backend. */
export type KudosDto = Schemas['ActivityKudosRead']

/** Raw comment payload as returned by the backend. */
export type CommentDto = Schemas['ActivityCommentRead']

/** One raw page of an activity's kudos. */
export type KudosPageDto = Schemas['ActivityKudosPage']

/** One raw page of an activity's comments. */
export type CommentPageDto = Schemas['ActivityCommentPage']

/**
 * A kudos given on an activity.
 *
 * @property id - The kudos id.
 * @property activityId - The activity the kudos is on.
 * @property userId - The user who gave it.
 * @property createdAt - ISO timestamp of when it was given.
 */
export interface Kudos {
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
 * One slice of an activity's kudos, newest first. A slice can be short or empty while `nextCursor`
 * is set, so a reader keeps loading until `nextCursor` is `null`.
 *
 * @property items - The kudos on this slice.
 * @property nextCursor - The cursor of the next slice, or `null` on the last one.
 * @property users - The giver of each kudos by user id; `null` for a user the server left out.
 */
export interface KudosSlice {
  items: Kudos[]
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
