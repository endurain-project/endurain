import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivitySocial } from '@/features/activities/types'
import type { LikeSlice } from '@/features/activitySocial/types'

import ActivitySocialBar from '@/features/activitySocial/components/ActivitySocialBar.vue'
import {
  fetchComments,
  fetchLikes,
  likeActivity,
  postComment,
  unlikeActivity,
} from '@/features/activitySocial/services/activitySocial'
import { useToasts } from '@/composables/useToasts'
import { HttpError } from '@/services/http'
import i18n from '@/i18n'

import { activityUuid, makeActivitySummary, userUuid } from './fixtures/activity'

vi.mock('vue-router', () => ({ RouterLink: { template: '<a><slot /></a>' } }))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  fetchLikes: vi.fn<typeof fetchLikes>(),
  fetchComments: vi.fn<typeof fetchComments>(),
  postComment: vi.fn<typeof postComment>(),
  likeActivity: vi.fn<typeof likeActivity>(),
  unlikeActivity: vi.fn<typeof unlikeActivity>(),
}))

const t = i18n.global.t
const ID = activityUuid(1)
const OWNER_ID = userUuid(7)
const VIEWER_ID = userUuid(8)
const SOCIAL: ActivitySocial = {
  likeCount: 4,
  commentCount: 2,
  viewerLikeId: null,
  isLikeListVisible: false,
  recentLikers: [],
}
const FACES = ['Ada', 'Bo', 'Cy', 'Di'].map((name, index) => ({
  id: userUuid(20 + index),
  name,
  username: name.toLowerCase(),
  city: null,
  avatarUrl: null,
}))
const LIKERS: LikeSlice = {
  items: [{ id: 'k1', activityId: ID, userId: VIEWER_ID, createdAt: '2026-01-01T00:00:00Z' }],
  nextCursor: null,
  users: new Map([
    [VIEWER_ID, { id: VIEWER_ID, name: 'Ada', username: 'ada', city: null, avatarUrl: null }],
  ]),
}

const mounted: ReturnType<typeof mount>[] = []

function mountBar(
  social: ActivitySocial | null,
  currentUserId: string | null = VIEWER_ID,
  extra: { openComments?: boolean } = {},
) {
  const wrapper = mount(ActivitySocialBar, {
    props: {
      activity: makeActivitySummary({ id: ID, userId: OWNER_ID, social }),
      currentUserId,
      ...extra,
    },
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return wrapper
}

function likeButton(wrapper: ReturnType<typeof mountBar>) {
  return wrapper.find('button[aria-pressed]')
}

beforeEach(() => {
  vi.mocked(fetchLikes).mockReset().mockResolvedValue(LIKERS)
  vi.mocked(fetchComments).mockReset().mockResolvedValue({
    items: [],
    nextCursor: null,
    users: new Map(),
  })
  vi.mocked(postComment).mockReset()
  vi.mocked(likeActivity).mockReset()
  vi.mocked(unlikeActivity).mockReset()
})

afterEach(() => {
  mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  document.body.innerHTML = ''
  const { toasts, dismiss } = useToasts()
  toasts.value.forEach((toast) => dismiss(toast.id))
})

/** The label of the dialog's selected tab; the dialog renders in a portal. */
function selectedTab(): string | undefined {
  return document.body.querySelector('[role="tab"][aria-selected="true"]')?.textContent?.trim()
}

describe('ActivitySocialBar', () => {
  it('renders nothing when the viewer gets no social data', () => {
    const wrapper = mountBar(null)

    expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
    expect(wrapper.text()).toBe('')
  })

  it('has no like button for the activity owner but still shows the counts', () => {
    const wrapper = mountBar(SOCIAL, OWNER_ID)

    expect(likeButton(wrapper).exists()).toBe(false)
    expect(wrapper.text()).toContain(t('activities.social.likeCount', { count: 4 }))
    expect(wrapper.text()).toContain(t('activities.social.commentCount', { count: 2 }))
  })

  it('reflects the viewer like in aria-pressed and the label', () => {
    const liked = mountBar({ ...SOCIAL, viewerLikeId: 'k1' })
    const notLiked = mountBar(SOCIAL)

    expect(likeButton(liked).attributes('aria-pressed')).toBe('true')
    expect(likeButton(liked).attributes('aria-label')).toBe(t('activities.social.like'))
    expect(likeButton(notLiked).attributes('aria-pressed')).toBe('false')
    expect(likeButton(notLiked).attributes('aria-label')).toBe(t('activities.social.like'))
  })

  it('opens the likers from the count only when the viewer may list them', async () => {
    const listable = mountBar({ ...SOCIAL, isLikeListVisible: true })
    const countLabel = t('activities.social.likeCount', { count: 4 })

    expect(fetchLikes).not.toHaveBeenCalled()
    await listable
      .findAll('button')
      .find((button) => button.text() === countLabel)!
      .trigger('click')
    await flushPromises()

    expect(fetchLikes).toHaveBeenCalledTimes(1)
    expect(document.body.textContent).toContain('Ada')

    vi.mocked(fetchLikes).mockClear()
    const hidden = mountBar(SOCIAL)

    expect(hidden.findAll('button').some((button) => button.text() === countLabel)).toBe(false)
    expect(hidden.text()).toContain(countLabel)
    expect(fetchLikes).not.toHaveBeenCalled()
  })

  it('opens the dialog on the comments tab from the comment count', async () => {
    const wrapper = mountBar(SOCIAL)
    const label = t('activities.social.commentCount', { count: 2 })

    await wrapper
      .findAll('button')
      .find((button) => button.text() === label)!
      .trigger('click')
    await flushPromises()

    expect(fetchComments).toHaveBeenCalledTimes(1)
    expect(fetchLikes).not.toHaveBeenCalled()
    expect(selectedTab()).toBe(t('activities.social.dialog.commentsTab', { count: 2 }))
  })

  it('opens the dialog on the likes tab from the like count', async () => {
    const wrapper = mountBar({ ...SOCIAL, isLikeListVisible: true })

    await wrapper
      .findAll('button')
      .find((button) => button.text() === t('activities.social.likeCount', { count: 4 }))!
      .trigger('click')
    await flushPromises()

    expect(selectedTab()).toBe(t('activities.social.dialog.likesTab', { count: 4 }))
    expect(fetchComments).not.toHaveBeenCalled()
  })

  it('has no likes tab when the viewer may not list the likers', async () => {
    const wrapper = mountBar(SOCIAL)

    await wrapper
      .findAll('button')
      .find((button) => button.text() === t('activities.social.commentCount', { count: 2 }))!
      .trigger('click')
    await flushPromises()

    const tabs = [...document.body.querySelectorAll('[role="tab"]')]
    expect(tabs.map((tab) => tab.textContent?.trim())).toEqual([
      t('activities.social.dialog.commentsTab', { count: 2 }),
    ])
  })

  it('names the activity in the dialog title and posts a comment from the dialog', async () => {
    vi.mocked(postComment).mockResolvedValue({
      id: 'c1',
      activityId: ID,
      userId: VIEWER_ID,
      body: 'Nice',
      createdAt: '2026-01-01T00:00:00Z',
      isDeletable: true,
    })
    const wrapper = mountBar(SOCIAL)
    await wrapper
      .findAll('button')
      .find((button) => button.text() === t('activities.social.commentCount', { count: 2 }))!
      .trigger('click')
    await flushPromises()

    expect(document.body.querySelector('[role="dialog"] h2')?.textContent).toContain(
      makeActivitySummary({ id: ID }).name,
    )

    const textarea = document.body.querySelector('textarea')!
    textarea.value = 'Nice'
    textarea.dispatchEvent(new Event('input'))
    await flushPromises()
    document.body.querySelector<HTMLButtonElement>('button[type="submit"]')!.click()
    await flushPromises()

    expect(postComment).toHaveBeenCalledWith(ID, 'Nice')
  })

  it('scrolls the thread and keeps the composer and the close button outside the scroll region', async () => {
    const wrapper = mountBar(SOCIAL)
    await wrapper
      .findAll('button')
      .find((button) => button.text() === t('activities.social.commentCount', { count: 2 }))!
      .trigger('click')
    await flushPromises()

    const thread = document.body.querySelector('[data-testid="comments-thread"]')!
    expect(thread.classList.contains('overflow-y-auto')).toBe(true)
    expect(thread.contains(document.body.querySelector('textarea'))).toBe(false)
    expect(thread.contains(document.body.querySelector('button[type="submit"]'))).toBe(false)
    expect(
      document.body.querySelector(
        `[role="dialog"] button[aria-label="${t('activities.social.dialog.close')}"]`,
      ),
    ).not.toBeNull()
  })

  it('opens the dialog on the comments tab on mount when asked to', async () => {
    mountBar({ ...SOCIAL, isLikeListVisible: true }, VIEWER_ID, { openComments: true })
    await flushPromises()

    expect(selectedTab()).toBe(t('activities.social.dialog.commentsTab', { count: 2 }))
    expect(fetchComments).toHaveBeenCalledTimes(1)
  })

  it('does not carry a comment draft over to another activity', async () => {
    const wrapper = mountBar(SOCIAL, VIEWER_ID, { openComments: true })
    await flushPromises()
    const textarea = () => document.body.querySelector('textarea')!
    textarea().value = 'Meant for the first activity'
    textarea().dispatchEvent(new Event('input'))
    await flushPromises()

    await wrapper.setProps({
      activity: makeActivitySummary({ id: activityUuid(2), userId: OWNER_ID, social: SOCIAL }),
    })
    await flushPromises()

    expect(textarea().value).toBe('')
  })

  it('keeps the dialog closed on mount by default', async () => {
    mountBar(SOCIAL)
    await flushPromises()

    expect(document.body.querySelector('[role="dialog"]')).toBeNull()
    expect(fetchComments).not.toHaveBeenCalled()
  })

  it('shows up to three recent likers next to the count, in the button that opens the likes', async () => {
    const wrapper = mountBar({ ...SOCIAL, isLikeListVisible: true, recentLikers: FACES })
    const button = wrapper
      .findAll('button')
      .find((candidate) => candidate.text() === t('activities.social.likeCount', { count: 4 }))!

    expect(button.findAll('[data-testid="liker-face"]')).toHaveLength(3)
    expect(wrapper.findAll('[data-testid="liker-face"]')).toHaveLength(3)

    await button.trigger('click')
    await flushPromises()

    expect(fetchLikes).toHaveBeenCalledTimes(1)
  })

  it('shows no faces when there are no recent likers', () => {
    const wrapper = mountBar({ ...SOCIAL, isLikeListVisible: true })

    expect(wrapper.find('[data-testid="liker-face"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="liker-facepile"]').exists()).toBe(false)
  })

  it('likes, and unlikes with the viewer like id', async () => {
    vi.mocked(likeActivity).mockResolvedValue({
      id: 'k9',
      activityId: ID,
      userId: VIEWER_ID,
      createdAt: '2026-01-01T00:00:00Z',
    })
    vi.mocked(unlikeActivity).mockResolvedValue(undefined)

    await likeButton(mountBar(SOCIAL)).trigger('click')
    await flushPromises()
    await likeButton(mountBar({ ...SOCIAL, viewerLikeId: 'k1' })).trigger('click')
    await flushPromises()

    expect(likeActivity).toHaveBeenCalledWith(ID)
    expect(unlikeActivity).toHaveBeenCalledWith(ID, 'k1')
  })

  it('stays silent on a like conflict and shows an error toast on any other failure', async () => {
    const { toasts } = useToasts()
    const wrapper = mountBar(SOCIAL)

    vi.mocked(likeActivity).mockRejectedValueOnce(
      new HttpError(409, 'Conflict', null, 'urn:endurain:error:conflict'),
    )
    await likeButton(wrapper).trigger('click')
    await flushPromises()

    expect(toasts.value).toHaveLength(0)

    vi.mocked(likeActivity).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    await likeButton(wrapper).trigger('click')
    await flushPromises()

    expect(toasts.value.map((toast) => toast.message)).toEqual([t('activities.social.likeError')])
  })
})
