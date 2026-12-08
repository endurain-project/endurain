import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { ActivitySocial } from '@/features/activities/types'
import type { KudosSlice } from '@/features/activitySocial/types'

import ActivitySocialBar from '@/features/activitySocial/components/ActivitySocialBar.vue'
import {
  fetchKudos,
  giveKudos,
  removeKudos,
} from '@/features/activitySocial/services/activitySocial'
import { useToasts } from '@/composables/useToasts'
import { HttpError } from '@/services/http'
import i18n from '@/i18n'

import { activityUuid, makeActivitySummary, userUuid } from './fixtures/activity'

vi.mock('vue-router', () => ({
  RouterLink: {
    props: ['to'],
    template: '<a :data-hash="to.hash" :data-id="to.params && to.params.id"><slot /></a>',
  },
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/activitySocial/services/activitySocial', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activitySocial/services/activitySocial')>()),
  fetchKudos: vi.fn<typeof fetchKudos>(),
  giveKudos: vi.fn<typeof giveKudos>(),
  removeKudos: vi.fn<typeof removeKudos>(),
}))

const t = i18n.global.t
const ID = activityUuid(1)
const OWNER_ID = userUuid(7)
const VIEWER_ID = userUuid(8)
const SOCIAL: ActivitySocial = {
  kudosCount: 4,
  commentCount: 2,
  viewerKudosId: null,
  isKudosListVisible: false,
}
const GIVERS: KudosSlice = {
  items: [{ id: 'k1', activityId: ID, userId: VIEWER_ID, createdAt: '2026-01-01T00:00:00Z' }],
  nextCursor: null,
  users: new Map([
    [VIEWER_ID, { id: VIEWER_ID, name: 'Ada', username: 'ada', city: null, avatarUrl: null }],
  ]),
}

const mounted: ReturnType<typeof mount>[] = []

function mountBar(social: ActivitySocial | null, currentUserId: string | null = VIEWER_ID) {
  const wrapper = mount(ActivitySocialBar, {
    props: { activity: makeActivitySummary({ id: ID, userId: OWNER_ID, social }), currentUserId },
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
    attachTo: document.body,
  })
  mounted.push(wrapper)
  return wrapper
}

function kudosButton(wrapper: ReturnType<typeof mountBar>) {
  return wrapper.find('button[aria-pressed]')
}

beforeEach(() => {
  vi.mocked(fetchKudos).mockReset().mockResolvedValue(GIVERS)
  vi.mocked(giveKudos).mockReset()
  vi.mocked(removeKudos).mockReset()
})

afterEach(() => {
  mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  const { toasts, dismiss } = useToasts()
  toasts.value.forEach((toast) => dismiss(toast.id))
})

describe('ActivitySocialBar', () => {
  it('renders nothing when the viewer gets no social data', () => {
    const wrapper = mountBar(null)

    expect(wrapper.find('[data-testid="activity-social-bar"]').exists()).toBe(false)
    expect(wrapper.text()).toBe('')
  })

  it('has no kudos button for the activity owner but still shows the counts', () => {
    const wrapper = mountBar(SOCIAL, OWNER_ID)

    expect(kudosButton(wrapper).exists()).toBe(false)
    expect(wrapper.text()).toContain(t('activities.social.kudosCount', { count: 4 }))
    expect(wrapper.text()).toContain(t('activities.social.commentCount', { count: 2 }))
  })

  it('reflects the viewer kudos in aria-pressed and the label', () => {
    const given = mountBar({ ...SOCIAL, viewerKudosId: 'k1' })
    const notGiven = mountBar(SOCIAL)

    expect(kudosButton(given).attributes('aria-pressed')).toBe('true')
    expect(kudosButton(given).attributes('aria-label')).toBe(t('activities.social.takeBackKudos'))
    expect(kudosButton(notGiven).attributes('aria-pressed')).toBe('false')
    expect(kudosButton(notGiven).attributes('aria-label')).toBe(t('activities.social.giveKudos'))
  })

  it('opens the givers from the count only when the viewer may list them', async () => {
    const listable = mountBar({ ...SOCIAL, isKudosListVisible: true })
    const countLabel = t('activities.social.kudosCount', { count: 4 })

    expect(fetchKudos).not.toHaveBeenCalled()
    await listable
      .findAll('button')
      .find((button) => button.text() === countLabel)!
      .trigger('click')
    await flushPromises()

    expect(fetchKudos).toHaveBeenCalledTimes(1)
    expect(document.body.textContent).toContain('Ada')

    vi.mocked(fetchKudos).mockClear()
    const hidden = mountBar(SOCIAL)

    expect(hidden.findAll('button').some((button) => button.text() === countLabel)).toBe(false)
    expect(hidden.text()).toContain(countLabel)
    expect(fetchKudos).not.toHaveBeenCalled()
  })

  it('links the comment count to the comments of the activity', () => {
    const link = mountBar(SOCIAL).find('a')

    expect(link.attributes('data-hash')).toBe('#comments')
    expect(link.attributes('data-id')).toBe(ID)
  })

  it('gives kudos, and takes them back with the viewer kudos id', async () => {
    vi.mocked(giveKudos).mockResolvedValue({
      id: 'k9',
      activityId: ID,
      userId: VIEWER_ID,
      createdAt: '2026-01-01T00:00:00Z',
    })
    vi.mocked(removeKudos).mockResolvedValue(undefined)

    await kudosButton(mountBar(SOCIAL)).trigger('click')
    await flushPromises()
    await kudosButton(mountBar({ ...SOCIAL, viewerKudosId: 'k1' })).trigger('click')
    await flushPromises()

    expect(giveKudos).toHaveBeenCalledWith(ID)
    expect(removeKudos).toHaveBeenCalledWith(ID, 'k1')
  })

  it('stays silent on a kudos conflict and shows an error toast on any other failure', async () => {
    const { toasts } = useToasts()
    const wrapper = mountBar(SOCIAL)

    vi.mocked(giveKudos).mockRejectedValueOnce(
      new HttpError(409, 'Conflict', null, 'urn:endurain:error:conflict'),
    )
    await kudosButton(wrapper).trigger('click')
    await flushPromises()

    expect(toasts.value).toHaveLength(0)

    vi.mocked(giveKudos).mockRejectedValueOnce(new HttpError(500, 'Server Error'))
    await kudosButton(wrapper).trigger('click')
    await flushPromises()

    expect(toasts.value.map((toast) => toast.message)).toEqual([t('activities.social.kudosError')])
  })
})
