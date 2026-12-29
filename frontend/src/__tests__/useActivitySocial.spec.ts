import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin, type InfiniteData } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ActivitySocial, WeekActivitiesPage } from '@/features/activities/types'

import {
  isLikeConflict,
  PENDING_LIKE_ID,
  useDeleteCommentMutation,
  useDeleteUserActivityCommentMutation,
  usePostCommentMutation,
  useToggleLikeMutation,
} from '@/features/activitySocial/composables/useActivitySocial'
import {
  deleteComment,
  deleteUserActivityComment,
  likeActivity,
  postComment,
  unlikeActivity,
} from '@/features/activitySocial/services/activitySocial'
import { HttpError } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'

import { activityUuid, makeActivity, userUuid } from './fixtures/activity'

vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  likeActivity: vi.fn<typeof likeActivity>(),
  unlikeActivity: vi.fn<typeof unlikeActivity>(),
  postComment: vi.fn<typeof postComment>(),
  deleteComment: vi.fn<typeof deleteComment>(),
  deleteUserActivityComment: vi.fn<typeof deleteUserActivityComment>(),
}))

const ID = activityUuid(5)
const SOCIAL: ActivitySocial = {
  likeCount: 3,
  commentCount: 2,
  viewerLikeId: null,
  isLikeListVisible: false,
  recentLikers: [],
}
const REAL_LIKE = {
  id: 'likes-1',
  activityId: ID,
  userId: userUuid(1),
  createdAt: '2026-01-01T00:00:00Z',
}
const COMMENT = {
  id: 'comment-1',
  activityId: ID,
  userId: userUuid(1),
  body: 'Nice',
  createdAt: '2026-01-01T00:00:00Z',
  isDeletable: true,
}

let wrapper: ReturnType<typeof mount> | undefined

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.clearAllMocks()
})

/** Mounts a component that runs a composable against the given client and returns its result. */
function mountComposable<T>(queryClient: QueryClient, use: () => T): T {
  let result: T | undefined
  wrapper = mount(
    defineComponent({
      setup() {
        result = use()
        return () => h('div')
      },
    }),
    { global: { plugins: [[VueQueryPlugin, { queryClient }]] } },
  )
  if (!result) {
    throw new Error('Composable was not initialized')
  }
  return result
}

function seededClient(): QueryClient {
  const queryClient = new QueryClient()
  queryClient.setQueryData(
    queryKeys.activities.detail(ID),
    makeActivity({ id: ID, social: SOCIAL }),
  )
  queryClient.setQueryData(queryKeys.activities.likes(ID), { pages: [], pageParams: [] })
  queryClient.setQueryData(queryKeys.activities.comments(ID), { pages: [], pageParams: [] })
  return queryClient
}

function socialOf(queryClient: QueryClient): ActivitySocial | null | undefined {
  return queryClient.getQueryData<{ social: ActivitySocial | null }>(
    queryKeys.activities.detail(ID),
  )?.social
}

function isInvalidated(queryClient: QueryClient, key: readonly unknown[]): boolean {
  return queryClient.getQueryState(key)?.isInvalidated ?? false
}

describe('useToggleLikeMutation', () => {
  it('shows the like at once with a pending id, then the real id', async () => {
    const queryClient = seededClient()
    let resolve: (value: typeof REAL_LIKE) => void = () => {}
    vi.mocked(likeActivity).mockReturnValue(new Promise((done) => (resolve = done)))
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    const pending = mutation.mutateAsync({ activityId: ID, likeId: null })
    await flushPromises()

    expect(socialOf(queryClient)).toMatchObject({ likeCount: 4, viewerLikeId: PENDING_LIKE_ID })

    resolve(REAL_LIKE)
    await pending
    await flushPromises()

    expect(socialOf(queryClient)).toMatchObject({ likeCount: 4, viewerLikeId: 'likes-1' })
    expect(isInvalidated(queryClient, queryKeys.activities.likes(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })

  it('refetches the lists once settled, since only the server knows the recent likers', async () => {
    const queryClient = seededClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    queryClient.setQueryData(feedKey, { pages: [], pageParams: [] })
    vi.mocked(likeActivity).mockResolvedValue(REAL_LIKE)
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    await mutation.mutateAsync({ activityId: ID, likeId: null })
    await flushPromises()

    expect(isInvalidated(queryClient, feedKey)).toBe(true)
  })

  it('leaves the lists alone while another like is pending, so its shown like is not overwritten', async () => {
    const queryClient = seededClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    queryClient.setQueryData(feedKey, { pages: [], pageParams: [] })
    let resolveSecond: (value: typeof REAL_LIKE) => void = () => {}
    vi.mocked(likeActivity).mockImplementation((activityId) =>
      activityId === ID
        ? Promise.resolve(REAL_LIKE)
        : new Promise((done) => (resolveSecond = done)),
    )
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    const first = mutation.mutateAsync({ activityId: ID, likeId: null })
    const second = mutation.mutateAsync({ activityId: activityUuid(6), likeId: null })
    await first
    await flushPromises()

    expect(isInvalidated(queryClient, feedKey)).toBe(false)

    resolveSecond({ ...REAL_LIKE, id: 'likes-2', activityId: activityUuid(6) })
    await second
    await flushPromises()

    expect(isInvalidated(queryClient, feedKey)).toBe(true)
  })

  it('removes the like at once and sends the viewer like id', async () => {
    const queryClient = seededClient()
    queryClient.setQueryData(
      queryKeys.activities.detail(ID),
      makeActivity({ id: ID, social: { ...SOCIAL, likeCount: 4, viewerLikeId: 'likes-1' } }),
    )
    vi.mocked(unlikeActivity).mockResolvedValue()
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    await mutation.mutateAsync({ activityId: ID, likeId: 'likes-1' })

    expect(unlikeActivity).toHaveBeenCalledWith(ID, 'likes-1')
    expect(socialOf(queryClient)).toMatchObject({ likeCount: 3, viewerLikeId: null })
  })

  it('rolls back a failed like', async () => {
    const queryClient = seededClient()
    vi.mocked(likeActivity).mockRejectedValue(new Error('boom'))
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    await expect(mutation.mutateAsync({ activityId: ID, likeId: null })).rejects.toThrow('boom')
    await flushPromises()

    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, queryKeys.activities.likes(ID))).toBe(true)
  })

  it('rolls back only the failed like, so a like on another activity meanwhile stays in the lists', async () => {
    const queryClient = seededClient()
    const OTHER = activityUuid(6)
    const listKey = queryKeys.activities.weekActivities('u', 0, 'monday')
    queryClient.setQueryData(listKey, {
      pages: [
        { items: [makeActivity({ id: ID, social: SOCIAL })], nextPage: 2 },
        { items: [makeActivity({ id: OTHER, social: SOCIAL })], nextPage: null },
      ],
      pageParams: [1, 2],
    })
    let fail: (error: Error) => void = () => {}
    vi.mocked(likeActivity).mockImplementation((activityId) =>
      activityId === ID
        ? new Promise((_, reject) => (fail = reject))
        : Promise.resolve({ ...REAL_LIKE, id: 'likes-2', activityId: OTHER }),
    )
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    const failed = mutation
      .mutateAsync({ activityId: ID, likeId: null })
      .catch((error: unknown) => error)
    await flushPromises()
    await mutation.mutateAsync({ activityId: OTHER, likeId: null })
    fail(new Error('boom'))
    expect(await failed).toEqual(new Error('boom'))
    await flushPromises()

    const list = queryClient
      .getQueryData<InfiniteData<WeekActivitiesPage>>(listKey)
      ?.pages.flatMap((page) => page.items)
    expect(list?.find((activity) => activity.id === ID)?.social).toEqual(SOCIAL)
    expect(list?.find((activity) => activity.id === OTHER)?.social).toMatchObject({
      likeCount: 4,
      viewerLikeId: 'likes-2',
    })
  })

  it('rolls back a conflict and refetches the lists and the detail', async () => {
    const queryClient = seededClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    queryClient.setQueryData(feedKey, { pages: [], pageParams: [] })
    const conflict = new HttpError(409, 'Conflict', 'dup', 'urn:endurain:error:conflict', null)
    vi.mocked(likeActivity).mockRejectedValue(conflict)
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    await expect(mutation.mutateAsync({ activityId: ID, likeId: null })).rejects.toBe(conflict)
    await flushPromises()

    expect(isLikeConflict(conflict)).toBe(true)
    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, feedKey)).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })

  it('refetches the lists and the detail after a failed unlike that is not a conflict', async () => {
    const queryClient = seededClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    queryClient.setQueryData(feedKey, { pages: [], pageParams: [] })
    const gone = new HttpError(404, 'Not Found', 'x', 'urn:endurain:error:not-found', null)
    vi.mocked(unlikeActivity).mockRejectedValue(gone)
    const mutation = mountComposable(queryClient, useToggleLikeMutation)

    await expect(mutation.mutateAsync({ activityId: ID, likeId: 'likes-1' })).rejects.toBe(gone)
    await flushPromises()

    expect(isInvalidated(queryClient, feedKey)).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })

  it('does not treat other errors as a like conflict', () => {
    expect(isLikeConflict(new Error('boom'))).toBe(false)
    expect(
      isLikeConflict(new HttpError(404, 'Not Found', 'x', 'urn:endurain:error:not-found', null)),
    ).toBe(false)
  })
})

describe('comment mutations', () => {
  it('posting refreshes the comments and raises the cached count', async () => {
    const queryClient = seededClient()
    vi.mocked(postComment).mockResolvedValue(COMMENT)
    const mutation = mountComposable(queryClient, usePostCommentMutation)

    await mutation.mutateAsync({ activityId: ID, body: 'Nice' })
    await flushPromises()

    expect(postComment).toHaveBeenCalledWith(ID, 'Nice')
    expect(socialOf(queryClient)).toMatchObject({ commentCount: 3 })
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.likes(ID))).toBe(false)
  })

  it('a failed post changes nothing', async () => {
    const queryClient = seededClient()
    vi.mocked(postComment).mockRejectedValue(new Error('cap'))
    const mutation = mountComposable(queryClient, usePostCommentMutation)

    await expect(mutation.mutateAsync({ activityId: ID, body: 'Nice' })).rejects.toThrow('cap')

    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(false)
  })

  it('deleting refreshes the comments and lowers the cached count', async () => {
    const queryClient = seededClient()
    vi.mocked(deleteComment).mockResolvedValue()
    const mutation = mountComposable(queryClient, useDeleteCommentMutation)

    await mutation.mutateAsync({ activityId: ID, commentId: 'comment-1' })
    await flushPromises()

    expect(deleteComment).toHaveBeenCalledWith(ID, 'comment-1')
    expect(socialOf(queryClient)).toMatchObject({ commentCount: 1 })
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })

  it('a failed delete refetches the comments and the detail', async () => {
    const queryClient = seededClient()
    vi.mocked(deleteComment).mockRejectedValue(new Error('gone'))
    const mutation = mountComposable(queryClient, useDeleteCommentMutation)

    await expect(mutation.mutateAsync({ activityId: ID, commentId: 'comment-1' })).rejects.toThrow(
      'gone',
    )
    await flushPromises()

    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })
})

describe('useDeleteUserActivityCommentMutation', () => {
  it('refetches the comments, the detail and the lists of the activity the comment was on', async () => {
    const queryClient = seededClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    queryClient.setQueryData(feedKey, { pages: [], pageParams: [] })
    vi.mocked(deleteUserActivityComment).mockResolvedValue()
    const mutation = mountComposable(queryClient, () =>
      useDeleteUserActivityCommentMutation(userUuid(1)),
    )

    await mutation.mutateAsync({
      comment: COMMENT,
      stepUp: { currentPassword: 'admin-pw', mfaCode: null },
    })
    await flushPromises()

    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
    expect(isInvalidated(queryClient, feedKey)).toBe(true)
  })
})
