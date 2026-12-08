import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { KudosSlice } from '@/features/activitySocial/types'

import KudosListDialog from '@/features/activitySocial/components/KudosListDialog.vue'
import { fetchKudos } from '@/features/activitySocial/services/activitySocial'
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
  fetchKudos: vi.fn<typeof fetchKudos>(),
}))

const t = i18n.global.t
const ID = activityUuid(1)
const ADA = { id: userUuid(1), name: 'Ada', username: 'ada', city: null, avatarUrl: null }

function slice(partial: Partial<KudosSlice>): KudosSlice {
  return { items: [], nextCursor: null, users: new Map(), ...partial }
}

let wrapper: VueWrapper | undefined

function mountDialog(open = true) {
  wrapper = mount(KudosListDialog, {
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
    (button) => button.textContent?.trim() === t('activities.social.kudosDialog.loadMore'),
  )
}

beforeEach(() => {
  vi.mocked(fetchKudos).mockReset()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

describe('KudosListDialog', () => {
  it('does not load the givers while closed', async () => {
    mountDialog(false)
    await flushPromises()

    expect(fetchKudos).not.toHaveBeenCalled()
  })

  it('keeps offering "Load more" after an empty slice while a next page exists', async () => {
    vi.mocked(fetchKudos)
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
    expect(dialogText()).not.toContain(t('activities.social.kudosDialog.empty'))

    loadMoreButton()!.click()
    await flushPromises()

    expect(vi.mocked(fetchKudos).mock.calls[1]?.[1]).toBe('c1')
    expect(dialogText()).toContain('Ada')
    expect(loadMoreButton()).toBeUndefined()
  })

  it('shows the empty state when there are no givers and no next page', async () => {
    vi.mocked(fetchKudos).mockResolvedValueOnce(slice({}))
    mountDialog()
    await flushPromises()

    expect(dialogText()).toContain(t('activities.social.kudosDialog.empty'))
  })

  it('shows an error with a retry', async () => {
    vi.mocked(fetchKudos).mockRejectedValue(new Error('boom'))
    mountDialog()
    await vi.waitFor(() =>
      expect(dialogText()).toContain(t('activities.social.kudosDialog.loadError')),
    )

    expect(dialogText()).toContain(t('activities.error.retry'))
  })
})
