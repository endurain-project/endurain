import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { LikeSlice } from '@/features/activitySocial/types'

import LikesListDialog from '@/features/activitySocial/components/LikesListDialog.vue'
import { fetchLikes } from '@/features/activitySocial/services/activitySocial'
import i18n from '@/i18n'

import { activityUuid, userUuid } from './fixtures/activity'

vi.mock('vue-router', () => ({ RouterLink: { template: '<a><slot /></a>' } }))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  fetchLikes: vi.fn<typeof fetchLikes>(),
}))

const t = i18n.global.t
const ID = activityUuid(1)
const ADA = { id: userUuid(1), name: 'Ada', username: 'ada', city: null, avatarUrl: null }

function slice(partial: Partial<LikeSlice>): LikeSlice {
  return { items: [], nextCursor: null, users: new Map(), ...partial }
}

let wrapper: VueWrapper | undefined

function mountDialog(open = true) {
  wrapper = mount(LikesListDialog, {
    props: { activityId: ID, open },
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

/** The dialog renders in a portal, so read it from the document. */
function dialogText(): string {
  return document.body.textContent ?? ''
}

function loadMoreButton(): HTMLButtonElement | undefined {
  return [...document.body.querySelectorAll('button')].find(
    (button) => button.textContent?.trim() === t('activities.social.likesDialog.loadMore'),
  )
}

beforeEach(() => {
  vi.mocked(fetchLikes).mockReset()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

describe('LikesListDialog', () => {
  it('does not load the likers while closed', async () => {
    mountDialog(false)
    await flushPromises()

    expect(fetchLikes).not.toHaveBeenCalled()
  })

  it('keeps offering "Load more" after an empty slice while a next page exists', async () => {
    vi.mocked(fetchLikes)
      .mockResolvedValueOnce(slice({ nextCursor: 'c1' }))
      .mockResolvedValueOnce(
        slice({
          items: [{ id: 'k1', activityId: ID, userId: ADA.id, createdAt: '2026-01-01T00:00:00Z' }],
          users: new Map([[ADA.id, ADA]]),
        }),
      )
    mountDialog()
    await flushPromises()

    expect(loadMoreButton()).toBeDefined()
    expect(dialogText()).not.toContain(t('activities.social.likesDialog.empty'))

    loadMoreButton()!.click()
    await flushPromises()

    expect(vi.mocked(fetchLikes).mock.calls[1]?.[1]).toBe('c1')
    expect(dialogText()).toContain('Ada')
    expect(loadMoreButton()).toBeUndefined()
  })

  it('shows the empty state when there are no likers and no next page', async () => {
    vi.mocked(fetchLikes).mockResolvedValueOnce(slice({}))
    mountDialog()
    await flushPromises()

    expect(dialogText()).toContain(t('activities.social.likesDialog.empty'))
  })

  it('shows an error with a retry', async () => {
    vi.mocked(fetchLikes).mockRejectedValue(new Error('boom'))
    mountDialog()
    await vi.waitFor(() =>
      expect(dialogText()).toContain(t('activities.social.likesDialog.loadError')),
    )

    expect(dialogText()).toContain(t('activities.error.retry'))
  })
})
