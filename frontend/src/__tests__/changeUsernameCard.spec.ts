import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'

import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'

import i18n from '@/i18n'
import { HttpError } from '@/services/http'
import ChangeUsernameCard from '@/features/security/components/ChangeUsernameCard.vue'
import { fieldByLabel } from './fixtures/field'

const start = vi.fn<(...args: unknown[]) => Promise<void>>()

const toastSuccess = vi.fn<(message: string) => void>()
const toastError = vi.fn<(message: string) => void>()
vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ success: toastSuccess, error: toastError }),
}))
vi.mock('@/features/security/composables/useIdpStepUp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/security/composables/useIdpStepUp')>()),
  useIdpStepUp: () => ({ start }),
  useIdpReauthChallenge: () => () => false,
}))
const change = vi.fn<(...args: unknown[]) => void>()
vi.mock('@/features/security/composables/useSecurity', () => ({
  useChangeUsernameMutation: () => ({ mutate: change, isPending: ref(false) }),
}))
vi.mock('@/features/security/composables/useLinkedAccounts', () => ({
  useLinkedProvidersQuery: () => ({
    data: computed(() => [
      {
        id: '00000000-0000-4000-8000-000000000001',
        idpId: '00000000-0000-4000-8000-000000000011',
        name: 'Keycloak',
        slug: 'kc',
        icon: null,
      },
    ]),
    isPending: computed(() => false),
    isError: computed(() => false),
  }),
}))

const mounted: Array<{ unmount: () => void }> = []

function mountCard(
  resume: IdpStepUpResume | null = null,
  props: { hasLocalPassword?: boolean; mfaEnabled?: boolean } = {},
) {
  const wrapper = mount(ChangeUsernameCard, {
    props: { username: 'joao', hasLocalPassword: false, mfaEnabled: false, resume, ...props },
    global: { plugins: [i18n] },
  })
  mounted.push(wrapper)
  return wrapper
}

const resumed: IdpStepUpResume = {
  action: 'username_change',
  reauth: { ticket: 't', codeVerifier: 'v' },
  pending: {},
}

describe('ChangeUsernameCard', () => {
  afterEach(() => {
    start.mockReset()
    toastSuccess.mockReset()
    toastError.mockReset()
    change.mockReset()
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  })

  it('signs the other sessions out by default', () => {
    const wrapper = mountCard()
    expect(wrapper.find<HTMLInputElement>('[role="switch"]').element.checked).toBe(true)
  })

  it('carries the sign-out-other-sessions choice through the identity-provider sign-in', async () => {
    const wrapper = mountCard()
    await wrapper.find('[role="switch"]').setValue(true)
    const button = wrapper.findAll('button').find((b) => b.text() === 'Continue with Keycloak')
    await button!.trigger('click')
    expect(start).toHaveBeenCalledWith('00000000-0000-4000-8000-000000000011', 'username_change', {
      revokeOtherSessions: true,
    })
  })

  it('restores the choice when the sign-in returns, but never a new username', async () => {
    const wrapper = mountCard({ ...resumed, pending: { revokeOtherSessions: true } })
    await nextTick()
    expect(wrapper.find<HTMLInputElement>('[role="switch"]').element.checked).toBe(true)
    expect(fieldByLabel(wrapper, 'New username')!.element.value).toBe('')
  })

  it('does not submit the current username, whatever its case, as a change', async () => {
    const wrapper = mountCard(resumed)
    await nextTick()
    await fieldByLabel(wrapper, 'New username')!.setValue(' Joao ')
    expect(wrapper.text()).toContain('This is already your username.')
    expect(wrapper.find<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)

    await fieldByLabel(wrapper, 'New username')!.setValue('other')
    expect(wrapper.find<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(false)
  })

  it('refuses characters the server does not accept', async () => {
    const wrapper = mountCard(resumed)
    await nextTick()
    await fieldByLabel(wrapper, 'New username')!.setValue('not valid!')
    const error = fieldByLabel(wrapper, 'New username')!.attributes('aria-describedby')!
    expect(wrapper.get(`#${CSS.escape(error)}`).text()).toBe(
      i18n.global.t('settings.users.form.usernameInvalid'),
    )
    expect(wrapper.find<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)
  })

  it('asks for the password with a local password, and submits it with the new username', async () => {
    const wrapper = mountCard(null, { hasLocalPassword: true })
    await fieldByLabel(wrapper, 'New username')!.setValue('  other  ')
    expect(wrapper.find<HTMLButtonElement>('button[type="submit"]').element.disabled).toBe(true)

    await fieldByLabel(wrapper, 'Current password')!.setValue('secret')
    await wrapper.find('form').trigger('submit')

    expect(change).toHaveBeenCalledWith(
      {
        username: 'other',
        stepUp: { currentPassword: 'secret', mfaCode: null, idpReauth: null },
        revokeOtherSessions: true,
      },
      expect.anything(),
    )
  })

  it('confirms the change and clears the form', async () => {
    change.mockImplementation((_input, options) =>
      (options as { onSuccess: () => void }).onSuccess(),
    )
    const wrapper = mountCard(resumed)
    await nextTick()
    await fieldByLabel(wrapper, 'New username')!.setValue('other')
    await wrapper.find('form').trigger('submit')

    expect(toastSuccess).toHaveBeenCalledWith('Username changed.')
    expect(fieldByLabel(wrapper, 'New username')).toBeUndefined()
  })

  it('says so when the username is already taken (409)', async () => {
    change.mockImplementation((_input, options) =>
      (options as { onError: (error: Error) => void }).onError(
        new HttpError(409, 'Conflict', null, 'urn:endurain:error:conflict'),
      ),
    )
    const wrapper = mountCard(resumed)
    await nextTick()
    await fieldByLabel(wrapper, 'New username')!.setValue('other')
    await wrapper.find('form').trigger('submit')

    expect(toastError).toHaveBeenCalledWith('That username is already in use.')
  })

  it('shows a 422 on the username field instead of a toast', async () => {
    change.mockImplementation((_input, options) =>
      (options as { onError: (error: Error) => void }).onError(
        new HttpError(
          422,
          'Unprocessable Content',
          null,
          'urn:endurain:error:validation-failed',
          null,
          [{ field: 'body.username', message: 'm', type: 'string_too_short' }],
        ),
      ),
    )
    const wrapper = mountCard(resumed)
    await nextTick()
    await fieldByLabel(wrapper, 'New username')!.setValue('other')
    await wrapper.find('form').trigger('submit')

    expect(wrapper.text()).toContain(i18n.global.t('app.fieldError.tooShort'))
    expect(toastError).not.toHaveBeenCalled()

    await fieldByLabel(wrapper, 'New username')!.setValue('another')

    expect(wrapper.text()).not.toContain(i18n.global.t('app.fieldError.tooShort'))
  })
})
