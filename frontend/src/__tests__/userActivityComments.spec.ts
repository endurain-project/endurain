import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'
import type { Schemas } from '@/types'

import UserActivityCommentsList from '@/features/activitySocial/components/UserActivityCommentsList.vue'
import {
  deleteUserActivityComment,
  fetchUserActivityComments,
  mapUserActivityComment,
} from '@/features/activitySocial/services/activitySocial'
import { useToasts } from '@/composables/useToasts'
import { HttpError, apiFetch } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'
import i18n from '@/i18n'

import { activityUuid, userUuid } from './fixtures/activity'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('@/features/security/composables/useAdminStepUp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/security/composables/useAdminStepUp')>()),
  useAdminStepUp: () => ({ requirePassword: ref(true), requireMfa: ref(false) }),
}))
vi.mock('vue-router', () => ({
  RouterLink: {
    props: ['to'],
    template: '<a :data-id="to.params && to.params.id"><slot /></a>',
  },
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

const t = i18n.global.t
const USER_ID = userUuid(3)

/** Builds a wire comment as the admin listing returns it. */
function makeDto(
  n: number,
  overrides: Partial<Schemas['UserActivityCommentRead']> = {},
): Schemas['UserActivityCommentRead'] {
  return {
    id: `comment-${n}`,
    activity_id: activityUuid(n),
    user_id: USER_ID,
    body: `Body ${n}`,
    created_at: '2026-03-01T10:00:00Z',
    ...overrides,
  }
}

function page(items: Schemas['UserActivityCommentRead'][], next: string | null = null) {
  return { items, next_cursor: next, num_records: items.length }
}

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

describe('user activity comments service', () => {
  it('maps the wire shape', () => {
    expect(mapUserActivityComment(makeDto(1))).toEqual({
      id: 'comment-1',
      activityId: activityUuid(1),
      userId: USER_ID,
      body: 'Body 1',
      createdAt: '2026-03-01T10:00:00Z',
    })
  })

  it('reads a slice of a user comments with and without a cursor', async () => {
    vi.mocked(apiFetch).mockResolvedValue(page([makeDto(1)], 'next-1'))

    const first = await fetchUserActivityComments(USER_ID, null)
    await fetchUserActivityComments(USER_ID, 'a b')

    expect(first.nextCursor).toBe('next-1')
    expect(first.items).toHaveLength(1)
    expect(apiFetch).toHaveBeenNthCalledWith(
      1,
      `/users/${USER_ID}/activity-comments`,
      expect.anything(),
    )
    expect(apiFetch).toHaveBeenNthCalledWith(
      2,
      `/users/${USER_ID}/activity-comments?cursor=a+b`,
      expect.anything(),
    )
  })

  it('deletes a comment of a user with the administrator step-up', async () => {
    vi.mocked(apiFetch).mockResolvedValue(undefined)

    await deleteUserActivityComment(USER_ID, 'comment-1', {
      currentPassword: 'admin-pw',
      mfaCode: null,
    })

    expect(apiFetch).toHaveBeenCalledWith(`/users/${USER_ID}/activity-comments/comment-1/delete`, {
      method: 'POST',
      body: JSON.stringify({ step_up: { current_password: 'admin-pw', mfa_code: null } }),
      responseType: 'void',
    })
  })
})

describe('UserActivityCommentsList', () => {
  const mounted: ReturnType<typeof mount>[] = []
  let client: QueryClient

  function mountList(resume: IdpStepUpResume | null = null) {
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = mount(UserActivityCommentsList, {
      props: { userId: USER_ID, resume },
      global: { plugins: [i18n, [VueQueryPlugin, { queryClient: client }]] },
      attachTo: document.body,
    })
    mounted.push(wrapper)
    return wrapper
  }

  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
    const { toasts, dismiss } = useToasts()
    toasts.value.forEach((toast) => dismiss(toast.id))
  })

  it('shows the loading state, then each comment as plain text linked to its activity', async () => {
    vi.mocked(apiFetch).mockResolvedValue(
      page([makeDto(1, { body: '<b>hi</b> *there*' }), makeDto(2)]),
    )
    const wrapper = mountList()

    expect(wrapper.find('[aria-busy="true"]').exists()).toBe(true)
    await flushPromises()

    expect(wrapper.find('[aria-busy="true"]').exists()).toBe(false)
    expect(wrapper.findAll('li')).toHaveLength(2)
    expect(wrapper.find('b').exists()).toBe(false)
    expect(wrapper.text()).toContain('<b>hi</b> *there*')
    expect(wrapper.find('[dir="auto"]').exists()).toBe(true)
    expect(wrapper.findAll('a').map((a) => a.attributes('data-id'))).toEqual([
      activityUuid(1),
      activityUuid(2),
    ])
  })

  it('shows the empty state', async () => {
    vi.mocked(apiFetch).mockResolvedValue(page([]))
    const wrapper = mountList()
    await flushPromises()

    expect(wrapper.text()).toContain(t('settings.users.comments.empty'))
  })

  it('shows the error state and retries', async () => {
    vi.mocked(apiFetch).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    const wrapper = mountList()
    await flushPromises()

    expect(wrapper.text()).toContain(t('settings.users.comments.error'))
    vi.mocked(apiFetch).mockResolvedValue(page([makeDto(1)]))
    await wrapper
      .findAll('button')
      .find((button) => button.text() === t('settings.users.comments.retry'))!
      .trigger('click')
    await flushPromises()

    expect(wrapper.findAll('li')).toHaveLength(1)
  })

  it('loads the next slice from the cursor', async () => {
    vi.mocked(apiFetch)
      .mockResolvedValueOnce(page([makeDto(1)], 'c2'))
      .mockResolvedValueOnce(page([makeDto(2)]))
    const wrapper = mountList()
    await flushPromises()

    const more = wrapper
      .findAll('button')
      .find((button) => button.text() === t('settings.users.comments.loadMore'))!
    await more.trigger('click')
    await flushPromises()

    expect(apiFetch).toHaveBeenLastCalledWith(
      `/users/${USER_ID}/activity-comments?cursor=c2`,
      expect.anything(),
    )
    expect(wrapper.findAll('li')).toHaveLength(2)
    expect(
      wrapper.findAll('button').some((b) => b.text() === t('settings.users.comments.loadMore')),
    ).toBe(false)
  })

  /** Opens the delete dialog of the first comment and types the administrator's password. */
  async function startDelete(wrapper: ReturnType<typeof mountList>, password = 'admin-pw') {
    await wrapper
      .find(`button[aria-label="${t('settings.users.comments.delete')}"]`)
      .trigger('click')
    await flushPromises()
    const input = document.body.querySelector<HTMLInputElement>('#stepup-password')!
    input.value = password
    input.dispatchEvent(new Event('input'))
    await flushPromises()
  }

  function submitDelete(): void {
    document.body.querySelector('form')!.dispatchEvent(new Event('submit', { cancelable: true }))
  }

  it('asks for the administrator step-up, then deletes and refetches the list', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(page([makeDto(1)]))
    const wrapper = mountList()
    await flushPromises()
    const invalidate = vi.spyOn(client, 'invalidateQueries')

    await startDelete(wrapper)
    expect(apiFetch).toHaveBeenCalledTimes(1)

    vi.mocked(apiFetch).mockResolvedValueOnce(undefined).mockResolvedValueOnce(page([]))
    submitDelete()
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledWith(`/users/${USER_ID}/activity-comments/comment-1/delete`, {
      method: 'POST',
      body: JSON.stringify({ step_up: { current_password: 'admin-pw', mfa_code: null } }),
      responseType: 'void',
    })
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: queryKeys.users.activityComments(USER_ID),
    })
    expect(wrapper.text()).toContain(t('settings.users.comments.empty'))
  })

  it('reports a refused step-up and keeps the dialog open to retry', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(page([makeDto(1)]))
    const wrapper = mountList()
    await flushPromises()
    await startDelete(wrapper, 'wrong')

    vi.mocked(apiFetch).mockRejectedValueOnce(
      new HttpError(403, 'Forbidden', null, 'urn:endurain:error:step-up-failed'),
    )
    submitDelete()
    await flushPromises()

    expect(useToasts().toasts.value.map((toast) => toast.message)).toContain(
      t('settings.security.linked.invalidCredentials'),
    )
    expect(document.body.querySelector('#stepup-password')).not.toBeNull()
  })

  it('reopens the delete dialog for the comment the identity-provider return was for', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(page([makeDto(1)]))
    const wrapper = mountList({
      action: 'admin_activity_comment_delete',
      reauth: { ticket: 't1', codeVerifier: 'v1' },
      pending: { userId: USER_ID, commentId: 'comment-1' },
    } as IdpStepUpResume)
    await flushPromises()

    expect(wrapper.findComponent({ name: 'StepUpDialog' }).props('open')).toBe(true)
  })

  it('reports a failed delete', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(page([makeDto(1)]))
    const wrapper = mountList()
    await flushPromises()
    await startDelete(wrapper)

    vi.mocked(apiFetch).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    submitDelete()
    await flushPromises()

    expect(useToasts().toasts.value.map((toast) => toast.message)).toContain(
      t('settings.users.comments.deleteError'),
    )
  })
})
