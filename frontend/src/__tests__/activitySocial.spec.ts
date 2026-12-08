import { beforeEach, describe, expect, it, vi } from 'vitest'

import { apiFetch } from '@/services/http'
import {
  deleteComment,
  fetchComments,
  fetchLikes,
  likeActivity,
  postComment,
  unlikeActivity,
} from '@/features/activitySocial/services/activitySocial'

import { activityUuid, userUuid } from './fixtures/activity'

vi.mock('@/services/http', () => ({ apiFetch: vi.fn<typeof apiFetch>() }))

const ID = activityUuid(1)
const USER = {
  id: userUuid(3),
  name: 'Ada',
  username: 'ada',
  city: null,
  photo_path: null,
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

describe('fetchLikes', () => {
  it('maps a slice, its cursor and its likers, and sends the cursor', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [
        { id: 'k1', activity_id: ID, user_id: userUuid(3), created_at: '2026-01-01T00:00:00Z' },
      ],
      next_cursor: 'next',
      num_records: 25,
      users: { [userUuid(3)]: USER },
    })

    const slice = await fetchLikes(ID, 'abc')

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe(`/activities/${ID}/likes?cursor=abc`)
    expect(slice.items).toEqual([
      { id: 'k1', activityId: ID, userId: userUuid(3), createdAt: '2026-01-01T00:00:00Z' },
    ])
    expect(slice.nextCursor).toBe('next')
    expect(slice.users.get(userUuid(3))?.username).toBe('ada')
  })

  it('keeps an empty slice that still has a cursor, with an unembedded liker as null', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [
        { id: 'k1', activity_id: ID, user_id: userUuid(4), created_at: '2026-01-01T00:00:00Z' },
      ],
      next_cursor: 'next',
      num_records: 25,
    })

    const slice = await fetchLikes(ID, null)

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe(`/activities/${ID}/likes`)
    expect(slice.users.get(userUuid(4))).toBeNull()
    expect(slice.nextCursor).toBe('next')
  })
})

describe('likeActivity and unlikeActivity', () => {
  it('posts idempotently and maps the like', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      id: 'k1',
      activity_id: ID,
      user_id: userUuid(3),
      created_at: '2026-01-01T00:00:00Z',
    })

    const likes = await likeActivity(ID)

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ID}/likes`, {
      method: 'POST',
      idempotent: true,
    })
    expect(likes.id).toBe('k1')
  })

  it('deletes with a void response', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(undefined)

    await unlikeActivity(ID, 'k1')

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ID}/likes/k1`, {
      method: 'DELETE',
      responseType: 'void',
    })
  })
})

describe('comments', () => {
  const dto = {
    id: 'c1',
    activity_id: ID,
    user_id: userUuid(3),
    body: 'Nice <b>run</b>',
    created_at: '2026-01-01T00:00:00Z',
    is_deletable: true,
  }

  it('maps a slice of comments and keeps the body as written', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      items: [dto],
      next_cursor: null,
      num_records: 25,
      users: { [userUuid(3)]: USER },
    })

    const slice = await fetchComments(ID, null)

    expect(vi.mocked(apiFetch).mock.calls[0]?.[0]).toBe(`/activities/${ID}/comments`)
    expect(slice.items[0]).toEqual({
      id: 'c1',
      activityId: ID,
      userId: userUuid(3),
      body: 'Nice <b>run</b>',
      createdAt: '2026-01-01T00:00:00Z',
      isDeletable: true,
    })
    expect(slice.nextCursor).toBeNull()
  })

  it('posts the body idempotently', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(dto)

    const comment = await postComment(ID, 'hello')

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ID}/comments`, {
      method: 'POST',
      body: JSON.stringify({ body: 'hello' }),
      idempotent: true,
    })
    expect(comment.id).toBe('c1')
  })

  it('deletes with a void response', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(undefined)

    await deleteComment(ID, 'c1')

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${ID}/comments/c1`, {
      method: 'DELETE',
      responseType: 'void',
    })
  })
})
