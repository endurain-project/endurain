import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ActivitySocial } from '@/features/activities/types'

import {
  isKudosConflict,
  PENDING_KUDOS_ID,
  useDeleteCommentMutation,
  usePostCommentMutation,
  useToggleKudosMutation,
} from '@/features/activitySocial/composables/useActivitySocial'
import {
  deleteComment,
  giveKudos,
  postComment,
  removeKudos,
} from '@/features/activitySocial/services/activitySocial'
import { HttpError } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'

import { activityUuid, makeActivity, userUuid } from './fixtures/activity'

vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  giveKudos: vi.fn<typeof giveKudos>(),
  removeKudos: vi.fn<typeof removeKudos>(),
  postComment: vi.fn<typeof postComment>(),
  deleteComment: vi.fn<typeof deleteComment>(),
}))

const ID = activityUuid(5)
const SOCIAL: ActivitySocial = {
  kudosCount: 3,
  commentCount: 2,
  viewerKudosId: null,
  isKudosListVisible: false,
}
const REAL_KUDOS = {
  id: 'kudos-1',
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
  queryClient.setQueryData(queryKeys.activities.kudos(ID), { pages: [], pageParams: [] })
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

describe('useToggleKudosMutation', () => {
  it('shows the give at once with a pending id, then the real id', async () => {
    const queryClient = seededClient()
    let resolve: (value: typeof REAL_KUDOS) => void = () => {}
    vi.mocked(giveKudos).mockReturnValue(new Promise((done) => (resolve = done)))
    const mutation = mountComposable(queryClient, useToggleKudosMutation)

    const pending = mutation.mutateAsync({ activityId: ID, kudosId: null })
    await flushPromises()

    expect(socialOf(queryClient)).toMatchObject({ kudosCount: 4, viewerKudosId: PENDING_KUDOS_ID })

    resolve(REAL_KUDOS)
    await pending
    await flushPromises()

    expect(socialOf(queryClient)).toMatchObject({ kudosCount: 4, viewerKudosId: 'kudos-1' })
    expect(isInvalidated(queryClient, queryKeys.activities.kudos(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })

  it('removes the kudos at once and sends the viewer kudos id', async () => {
    const queryClient = seededClient()
    queryClient.setQueryData(
      queryKeys.activities.detail(ID),
      makeActivity({ id: ID, social: { ...SOCIAL, kudosCount: 4, viewerKudosId: 'kudos-1' } }),
    )
    vi.mocked(removeKudos).mockResolvedValue()
    const mutation = mountComposable(queryClient, useToggleKudosMutation)

    await mutation.mutateAsync({ activityId: ID, kudosId: 'kudos-1' })

    expect(removeKudos).toHaveBeenCalledWith(ID, 'kudos-1')
    expect(socialOf(queryClient)).toMatchObject({ kudosCount: 3, viewerKudosId: null })
  })

  it('rolls back a failed give', async () => {
    const queryClient = seededClient()
    vi.mocked(giveKudos).mockRejectedValue(new Error('boom'))
    const mutation = mountComposable(queryClient, useToggleKudosMutation)

    await expect(mutation.mutateAsync({ activityId: ID, kudosId: null })).rejects.toThrow('boom')
    await flushPromises()

    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, queryKeys.activities.kudos(ID))).toBe(true)
  })

  it('rolls back a conflict and refetches the lists and the detail', async () => {
    const queryClient = seededClient()
    const feedKey = queryKeys.activities.userFeed('u', 25)
    queryClient.setQueryData(feedKey, { pages: [], pageParams: [] })
    const conflict = new HttpError(409, 'Conflict', 'dup', 'urn:endurain:error:conflict', null)
    vi.mocked(giveKudos).mockRejectedValue(conflict)
    const mutation = mountComposable(queryClient, useToggleKudosMutation)

    await expect(mutation.mutateAsync({ activityId: ID, kudosId: null })).rejects.toBe(conflict)
    await flushPromises()

    expect(isKudosConflict(conflict)).toBe(true)
    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, feedKey)).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.detail(ID))).toBe(true)
  })

  it('does not treat other errors as a kudos conflict', () => {
    expect(isKudosConflict(new Error('boom'))).toBe(false)
    expect(
      isKudosConflict(new HttpError(404, 'Not Found', 'x', 'urn:endurain:error:not-found', null)),
    ).toBe(false)
  })
})

describe('comment mutations', () => {
  it('posting refreshes the comments and raises the cached count', async () => {
    const queryClient = seededClient()
    vi.mocked(postComment).mockResolvedValue(COMMENT)
    const mutation = mountComposable(queryClient, () => usePostCommentMutation(ID))

    await mutation.mutateAsync('Nice')
    await flushPromises()

    expect(postComment).toHaveBeenCalledWith(ID, 'Nice')
    expect(socialOf(queryClient)).toMatchObject({ commentCount: 3 })
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(true)
    expect(isInvalidated(queryClient, queryKeys.activities.kudos(ID))).toBe(false)
  })

  it('a failed post changes nothing', async () => {
    const queryClient = seededClient()
    vi.mocked(postComment).mockRejectedValue(new Error('cap'))
    const mutation = mountComposable(queryClient, () => usePostCommentMutation(ID))

    await expect(mutation.mutateAsync('Nice')).rejects.toThrow('cap')

    expect(socialOf(queryClient)).toEqual(SOCIAL)
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(false)
  })

  it('deleting refreshes the comments and lowers the cached count', async () => {
    const queryClient = seededClient()
    vi.mocked(deleteComment).mockResolvedValue()
    const mutation = mountComposable(queryClient, () => useDeleteCommentMutation(ID))

    await mutation.mutateAsync('comment-1')
    await flushPromises()

    expect(deleteComment).toHaveBeenCalledWith(ID, 'comment-1')
    expect(socialOf(queryClient)).toMatchObject({ commentCount: 1 })
    expect(isInvalidated(queryClient, queryKeys.activities.comments(ID))).toBe(true)
  })
})
