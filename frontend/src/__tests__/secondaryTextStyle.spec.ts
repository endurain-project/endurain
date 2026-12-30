import { describe, expect, it, vi } from 'vitest'
import { computed, ref } from 'vue'
import { mount, RouterLinkStub, type VueWrapper } from '@vue/test-utils'

import type { PublicUser } from '@/features/users/types'

import i18n from '@/i18n'
import { MarkdownEditor } from '@/components/ui/markdown-editor'
import BlockedUsersCard from '@/features/followers/components/BlockedUsersCard.vue'
import FollowerListItem from '@/features/followers/components/FollowerListItem.vue'
import HomeProfileCard from '@/features/home/components/HomeProfileCard.vue'
import EmailCard from '@/features/serverSettings/components/EmailCard.vue'
import UserProfileHeader from '@/features/users/components/UserProfileHeader.vue'
import { userUuid } from './fixtures/activity'

const user = vi.hoisted((): PublicUser => ({
  id: '',
  name: 'Ana Silva',
  username: 'ana.silva',
  city: null,
  avatarUrl: null,
}))

vi.mock('@/features/users/composables/usePublicUser', () => ({
  usePublicUserQuery: () => ({ data: ref(user) }),
}))
vi.mock('@/features/followers/composables/useFollowers', () => {
  const mutation = () => ({ mutate: vi.fn<() => void>(), isPending: ref(false) })
  return {
    useAcceptFollowerMutation: mutation,
    useRemoveFollowerMutation: mutation,
    useUnfollowUserMutation: mutation,
    useUnblockUserMutation: mutation,
    useBlockedUsersQuery: () => ({
      data: ref([user]),
      isPending: ref(false),
      isError: ref(false),
    }),
  }
})
vi.mock('@/features/serverSettings/composables/useServerSettings', () => ({
  useMailSettingsQuery: () => ({
    data: computed(() => ({ version: 1, emailStatus: { configured: true, problems: [] } })),
    isPending: ref(false),
    isError: ref(false),
  }),
  useSendTestEmailMutation: () => ({
    mutate: vi.fn<() => void>(),
    isPending: ref(false),
    isError: ref(false),
    error: ref(null),
  }),
}))

const global = {
  plugins: [i18n],
  stubs: { RouterLink: RouterLinkStub, ConfirmDialog: true, MailSettingsForm: true },
}

/** The classes of the innermost element that shows exactly this text. */
function classesOf(wrapper: VueWrapper, text: string): string[] {
  const found = wrapper.findAll('p, span').find((element) => element.text() === text)
  if (!found) {
    throw new Error(`No element shows "${text}"`)
  }
  return found.classes()
}

describe('usernames', () => {
  it.each([
    [
      'a follower row',
      () =>
        mount(FollowerListItem, {
          props: { userId: userUuid(1), isAccepted: true, relation: 'follower', canManage: false },
          global,
        }),
    ],
    ['the blocked users', () => mount(BlockedUsersCard, { global })],
    [
      'the home profile card',
      () =>
        mount(HomeProfileCard, {
          props: { name: user.name, username: user.username, avatarUrl: null },
          global,
        }),
    ],
    ['the profile header', () => mount(UserProfileHeader, { props: { user }, global })],
  ])('keep their letter case in %s', (_name, mountIt) => {
    const wrapper = mountIt() as VueWrapper

    expect(classesOf(wrapper, `@${user.username}`)).toContain('text-hint')
    wrapper.unmount()
  })
})

describe('hints', () => {
  it.each([
    [
      'the Markdown editor',
      'app.markdownEditor.supported',
      () => mount(MarkdownEditor, { global }),
    ],
    ['the test email', 'settings.server.email.sendHint', () => mount(EmailCard, { global })],
  ])('use the hint style for %s', (_name, key, mountIt) => {
    const wrapper = mountIt() as VueWrapper

    expect(classesOf(wrapper, i18n.global.t(key))).toContain('text-hint')
    wrapper.unmount()
  })
})
