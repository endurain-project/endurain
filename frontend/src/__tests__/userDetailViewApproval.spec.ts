import { beforeEach, describe, expect, it, vi } from 'vitest'

import { computed, nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'

import type { ManagedUser } from '@/features/users/types'

import i18n from '@/i18n'
import PhotoCropDialog from '@/components/PhotoCropDialog.vue'
import UserDetailView from '@/features/users/views/UserDetailView.vue'
import { userUuid } from './fixtures/activity'

const state = vi.hoisted(() => ({
  requireVerification: false,
  user: null as unknown,
  currentUser: null as { id: string } | null,
  uploadPhoto:
    vi.fn<
      (variables: { userId: string; file: File }, options: { onSuccess: () => void }) => void
    >(),
}))

const { route } = await vi.hoisted(async () => {
  const { reactive } = await import('vue')
  return { route: reactive({ params: { id: '00000000-0000-4000-8000-000000000002' }, path: '' }) }
})

vi.mock('vue-router', () => ({
  RouterLink: { props: ['to'], template: '<a :data-to="to.name"><slot /></a>' },
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
}))
vi.mock('@/features/config/composables/usePublicServerSettings', () => ({
  usePublicServerSettings: () => ({
    serverSettings: computed(() => ({
      signup_require_email_verification: state.requireVerification,
    })),
  }),
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(state.currentUser) }),
}))
vi.mock('@/features/security/composables/useIdpStepUp', () => ({
  consumeIdpStepUpReturn: () => null,
}))
vi.mock('@/features/users/composables/useUsers', () => ({
  useApproveUserMutation: () => ({ isPending: ref(false), mutate: vi.fn<() => void>() }),
  useDeleteUserPhotoMutation: () => ({ isPending: ref(false), mutate: vi.fn<() => void>() }),
  useUploadUserPhotoMutation: () => ({ isPending: ref(false), mutate: state.uploadPhoto }),
  useUserQuery: () => ({
    data: ref(state.user),
    isPending: ref(false),
    isError: ref(false),
    refetch: vi.fn<() => void>(),
  }),
}))

function pendingUser(emailVerified: boolean): ManagedUser {
  return {
    id: userUuid(2),
    version: 1,
    name: 'Ada',
    username: 'ada',
    email: 'ada@example.com',
    accessType: 'regular',
    active: false,
    emailVerified,
    pendingEmail: null,
    pendingEmailExpiresAt: null,
    deletionRequestedAt: null,
    pendingAdminApproval: true,
    mfaEnabled: false,
    externalAuthCount: 0,
    preferredLanguage: 'en',
    gender: 'unspecified',
    units: 'metric',
    weightUnits: null,
    currency: 'euro',
    firstDayOfWeek: 'monday',
    dateFormat: null,
    timeFormat: null,
    city: null,
    birthdate: null,
    height: null,
    photoPath: null,
    avatarUrl: null,
  }
}

function mountView() {
  return mount(UserDetailView, {
    global: {
      plugins: [i18n],
      stubs: {
        UserCredentialActionDialog: true,
        UserDeleteDialog: true,
        UserFormDialog: true,
        UserIdentityProvidersList: true,
        UserPasswordDialog: true,
        UserApiKeysList: true,
        UserSessionsList: true,
        UserActivityCommentsList: true,
        UserStatusBadges: true,
        ConfirmDialog: true,
        PhotoCropDialog: true,
      },
    },
  })
}

function actionButton(wrapper: ReturnType<typeof mountView>, key: string) {
  const label = i18n.global.t(key)
  return wrapper.findAll('button').find((b) => b.text() === label)
}

describe('UserDetailView pending sign-up actions', () => {
  beforeEach(() => {
    state.requireVerification = false
  })

  it('disables approve, not reject, and shows the hint when verification is required', () => {
    state.requireVerification = true
    state.user = pendingUser(false)
    const wrapper = mountView()

    expect(
      actionButton(wrapper, 'settings.users.approval.approve')?.attributes('disabled'),
    ).toBeDefined()
    expect(
      actionButton(wrapper, 'settings.users.approval.reject')?.attributes('disabled'),
    ).toBeUndefined()
    expect(wrapper.text()).toContain(i18n.global.t('settings.users.approval.emailUnverifiedHint'))
  })

  it('enables both and hides the hint when verification is not required', () => {
    state.user = pendingUser(false)
    const wrapper = mountView()

    expect(
      actionButton(wrapper, 'settings.users.approval.approve')?.attributes('disabled'),
    ).toBeUndefined()
    expect(
      actionButton(wrapper, 'settings.users.approval.reject')?.attributes('disabled'),
    ).toBeUndefined()
    expect(wrapper.text()).not.toContain(
      i18n.global.t('settings.users.approval.emailUnverifiedHint'),
    )
  })
})

describe('UserDetailView password reset', () => {
  beforeEach(() => {
    state.user = pendingUser(true)
    state.currentUser = null
  })

  it('offers the reset for another user, without pointing to the own security settings', () => {
    state.currentUser = { id: userUuid(1) }
    const wrapper = mountView()

    expect(actionButton(wrapper, 'settings.users.password.button')).toBeDefined()
    expect(wrapper.find('[data-to="settings-security"]').exists()).toBe(false)
  })

  it("points to the security settings instead on the administrator's own page", () => {
    state.currentUser = { id: userUuid(2) }
    const wrapper = mountView()

    expect(actionButton(wrapper, 'settings.users.password.button')).toBeUndefined()
    expect(wrapper.text()).toContain(i18n.global.t('settings.users.detail.ownSecurityManagedIn'))
    expect(wrapper.get('[data-to="settings-security"]').text()).toBe(
      i18n.global.t('settings.profile.securitySettingsLink'),
    )
  })
})

describe('UserDetailView photo upload', () => {
  beforeEach(() => {
    route.params.id = userUuid(2)
    state.uploadPhoto.mockReset()
  })

  /** Picks a file in the view's hidden photo input. */
  async function pickFile(wrapper: ReturnType<typeof mountView>, file: File): Promise<void> {
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
  }

  it('opens the crop dialog on a picked image and uploads the cropped photo for the user', async () => {
    state.user = pendingUser(true)
    const wrapper = mountView()
    const picked = new File(['picked'], 'me.jpg', { type: 'image/jpeg' })
    const cropped = new File(['cropped'], 'photo.png', { type: 'image/png' })

    await pickFile(wrapper, picked)
    const dialog = wrapper.getComponent(PhotoCropDialog)
    expect(dialog.props()).toMatchObject({ open: true, file: picked })
    expect(state.uploadPhoto).not.toHaveBeenCalled()

    dialog.vm.$emit('confirm', cropped)
    expect(state.uploadPhoto).toHaveBeenCalledWith(
      { userId: userUuid(2), file: cropped },
      expect.anything(),
    )

    state.uploadPhoto.mock.calls[0]![1].onSuccess()
    await wrapper.vm.$nextTick()
    expect(dialog.props('open')).toBe(false)
  })

  it('does not open the crop dialog for a file that is not an image', async () => {
    state.user = pendingUser(true)
    const wrapper = mountView()

    await pickFile(wrapper, new File(['notes'], 'notes.txt', { type: 'text/plain' }))

    expect(wrapper.getComponent(PhotoCropDialog).props('open')).toBe(false)
    expect(state.uploadPhoto).not.toHaveBeenCalled()
  })

  it('drops the picked image when the page moves on to another user', async () => {
    state.user = pendingUser(true)
    const wrapper = mountView()
    await pickFile(wrapper, new File(['picked'], 'me.jpg', { type: 'image/jpeg' }))

    route.params.id = userUuid(3)
    await nextTick()

    expect(wrapper.getComponent(PhotoCropDialog).props()).toMatchObject({ open: false, file: null })
  })

  it('leaves the crop dialog of the next user open when the upload for the previous one ends', async () => {
    state.user = pendingUser(true)
    const wrapper = mountView()
    await pickFile(wrapper, new File(['picked'], 'me.jpg', { type: 'image/jpeg' }))
    wrapper
      .getComponent(PhotoCropDialog)
      .vm.$emit('confirm', new File(['cropped'], 'photo.png', { type: 'image/png' }))

    route.params.id = userUuid(3)
    await nextTick()
    await pickFile(wrapper, new File(['next'], 'next.jpg', { type: 'image/jpeg' }))
    state.uploadPhoto.mock.calls[0]?.[1].onSuccess()
    await nextTick()

    expect(wrapper.getComponent(PhotoCropDialog).props('open')).toBe(true)
  })
})
