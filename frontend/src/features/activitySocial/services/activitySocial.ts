import type {
  ActivityComment,
  CommentDto,
  CommentPageDto,
  CommentSlice,
  Kudos,
  KudosDto,
  KudosPageDto,
  KudosSlice,
} from '@/features/activitySocial/types'
import type { Schemas } from '@/types'

import { mapEmbeddedUsers, mapPublicUser } from '@/features/users/services/publicUsers'
import { apiFetch } from '@/services/http'

/**
 * Maps a raw kudos to the clean model.
 *
 * @param dto - The kudos wire payload.
 * @returns The kudos model.
 */
export function mapKudos(dto: KudosDto): Kudos {
  return {
    id: dto.id,
    activityId: dto.activity_id,
    userId: dto.user_id,
    createdAt: dto.created_at,
  }
}

/**
 * Maps a raw comment to the clean model.
 *
 * @param dto - The comment wire payload.
 * @returns The comment model.
 */
export function mapComment(dto: CommentDto): ActivityComment {
  return {
    id: dto.id,
    activityId: dto.activity_id,
    userId: dto.user_id,
    body: dto.body,
    createdAt: dto.created_at,
    isDeletable: dto.is_deletable,
  }
}

/**
 * Builds the query string of a cursor page.
 *
 * @param cursor - Opaque cursor from the previous slice, or null to start.
 * @returns The query string, with its leading `?` when a cursor is given.
 */
function cursorQuery(cursor: string | null): string {
  return cursor ? `?${new URLSearchParams({ cursor }).toString()}` : ''
}

/**
 * Reads one slice of the people who gave kudos to an activity, newest first. The server answers an
 * empty slice when the viewer may not list the givers.
 *
 * @param activityId - The activity.
 * @param cursor - Opaque cursor from the previous slice, or null to start.
 * @param signal - Optional abort signal for cancellation.
 * @returns The slice's kudos, the cursor for the next one, and each giver's profile.
 * @throws {HttpError} When the request fails.
 */
export async function fetchKudos(
  activityId: string,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<KudosSlice> {
  const page = await apiFetch<KudosPageDto>(
    `/activities/${activityId}/kudos${cursorQuery(cursor)}`,
    { signal },
  )
  const items = page.items.map(mapKudos)
  return {
    items,
    nextCursor: page.next_cursor ?? null,
    users: mapEmbeddedUsers(
      items.map((kudos) => kudos.userId),
      page.users,
      mapPublicUser,
    ),
  }
}

/**
 * Gives kudos to an activity.
 *
 * @param activityId - The activity.
 * @returns The new kudos.
 * @throws {HttpError} When the request fails; a `conflict` problem means the viewer already gave kudos.
 */
export async function giveKudos(activityId: string): Promise<Kudos> {
  const dto = await apiFetch<KudosDto>(`/activities/${activityId}/kudos`, {
    method: 'POST',
    idempotent: true,
  })
  return mapKudos(dto)
}

/**
 * Takes the viewer's kudos back.
 *
 * @param activityId - The activity.
 * @param kudosId - The viewer's kudos.
 * @throws {HttpError} When the request fails.
 */
export async function removeKudos(activityId: string, kudosId: string): Promise<void> {
  await apiFetch<void>(`/activities/${activityId}/kudos/${kudosId}`, {
    method: 'DELETE',
    responseType: 'void',
  })
}

/**
 * Reads one slice of the comments on an activity, newest first.
 *
 * @param activityId - The activity.
 * @param cursor - Opaque cursor from the previous slice, or null to start.
 * @param signal - Optional abort signal for cancellation.
 * @returns The slice's comments, the cursor for the next one, and each author's profile.
 * @throws {HttpError} When the request fails.
 */
export async function fetchComments(
  activityId: string,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<CommentSlice> {
  const page = await apiFetch<CommentPageDto>(
    `/activities/${activityId}/comments${cursorQuery(cursor)}`,
    { signal },
  )
  const items = page.items.map(mapComment)
  return {
    items,
    nextCursor: page.next_cursor ?? null,
    users: mapEmbeddedUsers(
      items.map((comment) => comment.userId),
      page.users,
      mapPublicUser,
    ),
  }
}

/**
 * Posts a comment on an activity.
 *
 * @param activityId - The activity.
 * @param body - The plain-text comment, 1 to 1000 characters.
 * @returns The new comment.
 * @throws {HttpError} When the request fails; a `conflict` problem means the viewer reached the comment limit.
 */
export async function postComment(activityId: string, body: string): Promise<ActivityComment> {
  const payload: Schemas['ActivityCommentCreate'] = { body }
  const dto = await apiFetch<CommentDto>(`/activities/${activityId}/comments`, {
    method: 'POST',
    body: JSON.stringify(payload),
    idempotent: true,
  })
  return mapComment(dto)
}

/**
 * Deletes a comment (its author or the activity's owner may).
 *
 * @param activityId - The activity.
 * @param commentId - The comment.
 * @throws {HttpError} When the request fails.
 */
export async function deleteComment(activityId: string, commentId: string): Promise<void> {
  await apiFetch<void>(`/activities/${activityId}/comments/${commentId}`, {
    method: 'DELETE',
    responseType: 'void',
  })
}
