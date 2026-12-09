import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivityComment, CommentSlice } from '@/features/activitySocial/types'

import ActivityCommentsCard from '@/features/activitySocial/components/ActivityCommentsCard.vue'
import {
  deleteComment,
  fetchComments,
  postComment,
} from '@/features/activitySocial/services/activitySocial'
import { useToasts } from '@/composables/useToasts'
import { HttpError } from '@/services/http'
import i18n from '@/i18n'

import { queryKeys } from '@/services/queryKeys'

import { activityUuid, makeActivity, userUuid } from './fixtures/activity'

vi.mock('vue-router', () => ({ RouterLink: { template: '<a><slot /></a>' } }))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  fetchComments: vi.fn<typeof fetchComments>(),
  postComment: vi.fn<typeof postComment>(),
  deleteComment: vi.fn<typeof deleteComment>(),
}))

const t = i18n.global.t
const ID = activityUuid(1)
const ADA = { id: userUuid(1), name: 'Ada', username: 'ada', city: null, avatarUrl: null }

function comment(id: string, body: string, overrides: Partial<ActivityComment> = {}) {
  return {
    id,
    activityId: ID,
    userId: ADA.id,
    body,
    createdAt: '2026-01-01T00:00:00Z',
    isDeletable: false,
    ...overrides,
  }
}

function slice(partial: Partial<CommentSlice>): CommentSlice {
  return { items: [], nextCursor: null, users: new Map([[ADA.id, ADA]]), ...partial }
}

let wrapper: VueWrapper | undefined

function mountCard() {
  wrapper = mount(ActivityCommentsCard, {
    props: { activityId: ID, commentCount: 2 },
    global: {
      plugins: [
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
    },
    attachTo: document.body,
  })
  return wrapper
}

function buttonWithText(label: string): HTMLButtonElement | undefined {
  return [...document.body.querySelectorAll('button')].find(
    (button) => button.textContent?.trim() === label,
  )
}

function textarea(): HTMLTextAreaElement {
  return document.body.querySelector('textarea')!
}

function postButton(): HTMLButtonElement {
  return document.body.querySelector('button[type="submit"]')!
}

async function type(value: string) {
  textarea().value = value
  textarea().dispatchEvent(new Event('input'))
  await flushPromises()
}

beforeEach(() => {
  vi.mocked(fetchComments).mockReset()
  vi.mocked(postComment).mockReset()
  vi.mocked(deleteComment).mockReset()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  const { toasts, dismiss } = useToasts()
  toasts.value.forEach((toast) => dismiss(toast.id))
})

describe('ActivityCommentsCard', () => {
  it('does not carry a draft over to another activity', async () => {
    vi.mocked(fetchComments).mockResolvedValue(slice({}))
    const card = mountCard()
    await flushPromises()
    await type('Meant for the first activity')

    await card.setProps({ activityId: activityUuid(2) })
    await flushPromises()

    expect(textarea().value).toBe('')
  })

  it('shows a loading state, then the thread oldest to newest', async () => {
    vi.mocked(fetchComments)
      .mockResolvedValueOnce(
        slice({ items: [comment('c3', 'third'), comment('c2', 'second')], nextCursor: 'c1' }),
      )
      .mockResolvedValueOnce(slice({ items: [comment('c1', 'first')] }))
    const card = mountCard()

    expect(card.find('[aria-busy="true"]').exists()).toBe(true)

    await flushPromises()
    buttonWithText(t('activities.social.comments.showOlder'))!.click()
    await flushPromises()

    const bodies = card.findAll('li p').map((p) => p.text())
    expect(bodies.filter((text) => ['first', 'second', 'third'].includes(text))).toEqual([
      'first',
      'second',
      'third',
    ])
  })

  it('shows an error with a retry that loads the comments again', async () => {
    vi.mocked(fetchComments).mockRejectedValueOnce(new Error('boom'))
    const card = mountCard()
    await flushPromises()

    expect(card.text()).toContain(t('activities.social.comments.loadError'))

    vi.mocked(fetchComments).mockResolvedValueOnce(slice({ items: [comment('c1', 'hello')] }))
    buttonWithText(t('activities.error.retry'))!.click()
    await flushPromises()

    expect(card.text()).toContain('hello')
  })

  it('shows the empty state when there are no comments', async () => {
    vi.mocked(fetchComments).mockResolvedValueOnce(slice({}))
    const card = mountCard()
    await flushPromises()

    expect(card.text()).toContain(t('activities.social.comments.empty'))
  })

  it('offers a delete only on comments the viewer may delete', async () => {
    vi.mocked(fetchComments).mockResolvedValueOnce(
      slice({
        items: [comment('c2', 'mine', { isDeletable: true }), comment('c1', 'theirs')],
      }),
    )
    const card = mountCard()
    await flushPromises()

    const items = card.findAll('li')
    const label = t('activities.social.comments.delete')
    expect(items).toHaveLength(2)
    expect(items.filter((item) => item.find(`[aria-label="${label}"]`).exists())).toHaveLength(1)
    expect(items[1]!.text()).toContain('mine')
    expect(items[1]!.find(`[aria-label="${label}"]`).exists()).toBe(true)
  })

  it('confirms before deleting a comment, then deletes it', async () => {
    vi.mocked(fetchComments).mockResolvedValue(
      slice({ items: [comment('c1', 'bye', { isDeletable: true })] }),
    )
    vi.mocked(deleteComment).mockResolvedValue(undefined)
    const card = mountCard()
    await flushPromises()

    card
      .find(`[aria-label="${t('activities.social.comments.delete')}"]`)
      .element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()

    expect(deleteComment).not.toHaveBeenCalled()

    buttonWithText(t('activities.social.comments.deleteConfirm'))!.click()
    await flushPromises()

    expect(deleteComment).toHaveBeenCalledWith(ID, 'c1')
  })

  it('disables posting for a blank draft and enables it for text', async () => {
    vi.mocked(fetchComments).mockResolvedValueOnce(slice({}))
    mountCard()
    await flushPromises()

    expect(postButton().disabled).toBe(true)

    await type('   \n ')
    expect(postButton().disabled).toBe(true)

    await type('hello')
    expect(postButton().disabled).toBe(false)
  })

  it('posts the draft and clears it', async () => {
    vi.mocked(fetchComments).mockResolvedValue(slice({}))
    vi.mocked(postComment).mockResolvedValue(comment('c1', 'hello'))
    mountCard()
    await flushPromises()

    await type('hello')
    postButton().click()
    await flushPromises()

    expect(postComment).toHaveBeenCalledWith(ID, 'hello')
    expect(textarea().value).toBe('')
  })

  it('counts a post on the activity it was made on when the card moves to another one meanwhile', async () => {
    const other = activityUuid(2)
    const social = {
      likeCount: 0,
      commentCount: 2,
      viewerLikeId: null,
      isLikeListVisible: false,
      recentLikers: [],
    }
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    queryClient.setQueryData(queryKeys.activities.detail(ID), makeActivity({ id: ID, social }))
    queryClient.setQueryData(
      queryKeys.activities.detail(other),
      makeActivity({ id: other, social }),
    )
    let resolve: (value: ActivityComment) => void = () => {}
    vi.mocked(fetchComments).mockResolvedValue(slice({}))
    vi.mocked(postComment).mockReturnValue(new Promise((done) => (resolve = done)))
    wrapper = mount(ActivityCommentsCard, {
      props: { activityId: ID, commentCount: 2 },
      global: { plugins: [i18n, [VueQueryPlugin, { queryClient }]] },
      attachTo: document.body,
    })
    await flushPromises()

    await type('hello')
    postButton().click()
    await flushPromises()
    await wrapper.setProps({ activityId: other })
    resolve(comment('c1', 'hello'))
    await flushPromises()

    const countOf = (id: string) =>
      queryClient.getQueryData<ReturnType<typeof makeActivity>>(queryKeys.activities.detail(id))
        ?.social?.commentCount
    expect(countOf(ID)).toBe(3)
    expect(countOf(other)).toBe(2)
  })

  it('closes the dialog, refetches and refocuses the composer when a delete fails', async () => {
    vi.mocked(fetchComments).mockResolvedValue(
      slice({ items: [comment('c1', 'bye', { isDeletable: true })] }),
    )
    vi.mocked(deleteComment).mockRejectedValue(new HttpError(404, 'Not Found'))
    const card = mountCard()
    await flushPromises()

    card
      .find(`[aria-label="${t('activities.social.comments.delete')}"]`)
      .element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    buttonWithText(t('activities.social.comments.deleteConfirm'))!.click()
    await flushPromises()

    expect(buttonWithText(t('activities.social.comments.deleteConfirm'))).toBeUndefined()
    expect(useToasts().toasts.value.map((toast) => toast.message)).toEqual([
      t('activities.social.comments.deleteError'),
    ])
    expect(fetchComments).toHaveBeenCalledTimes(2)
    expect(document.activeElement).toBe(textarea())
  })

  it('refocuses the composer after a comment is deleted', async () => {
    vi.mocked(fetchComments).mockResolvedValue(
      slice({ items: [comment('c1', 'bye', { isDeletable: true })] }),
    )
    vi.mocked(deleteComment).mockResolvedValue(undefined)
    const card = mountCard()
    await flushPromises()

    card
      .find(`[aria-label="${t('activities.social.comments.delete')}"]`)
      .element.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    buttonWithText(t('activities.social.comments.deleteConfirm'))!.click()
    await flushPromises()

    expect(document.activeElement).toBe(textarea())
  })

  it('keeps the composer focusable while posting and refocuses it afterwards', async () => {
    vi.mocked(fetchComments).mockResolvedValue(slice({}))
    let resolve: (value: ReturnType<typeof comment>) => void = () => {}
    vi.mocked(postComment).mockReturnValue(new Promise((done) => (resolve = done)))
    mountCard()
    await flushPromises()
    await type('hello')
    textarea().focus()

    postButton().click()
    await flushPromises()

    expect(textarea().disabled).toBe(false)
    expect(textarea().readOnly).toBe(true)
    expect(postButton().disabled).toBe(true)
    expect(document.activeElement).toBe(textarea())

    resolve(comment('c1', 'hello'))
    await flushPromises()

    expect(textarea().readOnly).toBe(false)
    expect(document.activeElement).toBe(textarea())
  })

  it('renders the body as text, not markup, and sets dir="auto" on it', async () => {
    vi.mocked(fetchComments).mockResolvedValueOnce(
      slice({ items: [comment('c1', 'a <b>bold</b> move')] }),
    )
    const card = mountCard()
    await flushPromises()

    const body = card.findAll('li p').find((p) => p.text().includes('bold'))!
    expect(body.text()).toBe('a <b>bold</b> move')
    expect(body.find('b').exists()).toBe(false)
    expect(body.attributes('dir')).toBe('auto')
  })

  it('shows the limit toast on a conflict, keeps the draft and does not reload the comments', async () => {
    vi.mocked(fetchComments).mockResolvedValue(slice({}))
    vi.mocked(postComment).mockRejectedValueOnce(
      new HttpError(409, 'Conflict', null, 'urn:endurain:error:conflict'),
    )
    const card = mountCard()
    await flushPromises()
    await type('one more')

    postButton().click()
    await flushPromises()

    const message = t('activities.social.comments.limitReached')
    expect(useToasts().toasts.value.map((toast) => toast.message)).toEqual([message])
    expect(card.find('[aria-live="polite"]').text()).toBe(message)
    expect(textarea().value).toBe('one more')
    expect(fetchComments).toHaveBeenCalledTimes(1)
  })

  it('shows a generic error toast on any other post failure', async () => {
    vi.mocked(fetchComments).mockResolvedValue(slice({}))
    vi.mocked(postComment).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    mountCard()
    await flushPromises()
    await type('hello')

    postButton().click()
    await flushPromises()

    expect(useToasts().toasts.value.map((toast) => toast.message)).toEqual([
      t('activities.social.comments.postError'),
    ])
    expect(textarea().value).toBe('hello')
  })

  it('keeps "Show older comments" after an empty slice while a next page exists', async () => {
    vi.mocked(fetchComments)
      .mockResolvedValueOnce(slice({ nextCursor: 'c1' }))
      .mockResolvedValueOnce(slice({ items: [comment('c1', 'old one')] }))
    const card = mountCard()
    await flushPromises()

    const showOlder = t('activities.social.comments.showOlder')
    expect(buttonWithText(showOlder)).toBeDefined()
    expect(card.text()).not.toContain(t('activities.social.comments.empty'))

    buttonWithText(showOlder)!.click()
    await flushPromises()

    expect(vi.mocked(fetchComments).mock.calls[1]?.[1]).toBe('c1')
    expect(card.text()).toContain('old one')
    expect(buttonWithText(showOlder)).toBeUndefined()
  })
})
