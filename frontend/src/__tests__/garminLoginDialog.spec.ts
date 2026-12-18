import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, nextTick, ref, type Ref } from 'vue'
import { mount } from '@vue/test-utils'

import type { GarminLinkStatus } from '@/features/integrations/types'

import { HttpError } from '@/services/http'

import i18n from '@/i18n'
import GarminLoginDialog from '@/features/integrations/components/GarminLoginDialog.vue'

type StartOptions = {
  onSuccess?: (job: GarminLinkStatus) => void
  onError?: (error: Error) => void
}
const linkMutate = vi.fn<(input: unknown, options: StartOptions) => void>()
const apiKeyMutate = vi.fn<(input: unknown, options: StartOptions) => void>()
const mfaMutate = vi.fn<(code: string) => void>()
const toastSuccess = vi.fn<(message: string) => void>()
const toastError = vi.fn<(message: string) => void>()
const statusData = ref<GarminLinkStatus | undefined>(undefined)

/** A link job as the server reports it. */
function linkJob(overrides: Partial<GarminLinkStatus>): GarminLinkStatus {
  return {
    id: '00000000-0000-4000-8000-0000000000a1',
    kind: 'garmin_link',
    created_at: '2026-01-01T00:00:00Z',
    status: 'running',
    mfa_required: false,
    error_code: null,
    ...overrides,
  }
}
const statusError = ref(false)
let followed: Ref<string | null>

const handleIdpChallenge = vi.fn<(error: unknown) => boolean>(() => false)
vi.mock('@/features/security/composables/useIdpStepUp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/security/composables/useIdpStepUp')>()),
  useIdpReauthChallenge: () => handleIdpChallenge,
}))

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({ success: toastSuccess, error: toastError }),
}))

vi.mock('@/features/integrations/composables/useIntegrations', () => ({
  useLinkGarminMutation: () => ({ mutate: linkMutate, isPending: computed(() => false) }),
  useLinkGarminApiKeyMutation: () => ({
    mutate: apiKeyMutate,
    isPending: computed(() => false),
  }),
  useSubmitGarminMfaMutation: () => ({ mutate: mfaMutate }),
  useGarminLinkQuery: (jobId: Ref<string | null>) => {
    followed = jobId
    return { data: statusData, isError: statusError }
  },
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

const passwordStepUp = { currentPassword: 'account-pw', mfaCode: null, idpReauth: null }

const mounted: Array<{ unmount: () => void }> = []

async function mountDialog(props: Record<string, unknown> = {}) {
  const wrapper = mount(GarminLoginDialog, {
    props: { open: false, requirePassword: true, requireMfa: false, ...props } as never,
    global: {
      plugins: [i18n],
      stubs: {
        Dialog: passthrough,
        DialogContent: passthrough,
        DialogHeader: passthrough,
        DialogTitle: passthrough,
        DialogDescription: passthrough,
        DialogFooter: passthrough,
        IdpStepUpSection: {
          name: 'IdpStepUpSection',
          props: ['pendingContext'],
          template: '<div data-testid="idp-section" />',
        },
      },
    },
  })
  mounted.push(wrapper)
  await wrapper.setProps({ open: true })
  return wrapper
}

/** Switches to the "Username and password" tab (the personal API key tab is the default). */
async function showPasswordTab(wrapper: Awaited<ReturnType<typeof mountDialog>>) {
  const trigger = wrapper
    .findAll('[role="tab"]')
    .find((tab) => tab.attributes('id')?.endsWith('trigger-password'))
  await trigger?.trigger('mousedown')
  await nextTick()
}

/** Fills the key and submits, then lets the start request be accepted. */
async function startKeyLink(wrapper: Awaited<ReturnType<typeof mountDialog>>) {
  await wrapper.find('#garmin-api-key').setValue(' key-123 ')
  await wrapper.find('#stepup-password').setValue('account-pw')
  await wrapper.find('form').trigger('submit')
  apiKeyMutate.mock.calls[0]?.[1].onSuccess?.(linkJob({ status: 'queued' }))
  await nextTick()
}

/** Fills the credentials and submits, then lets the start request be accepted. */
async function startLink(wrapper: Awaited<ReturnType<typeof mountDialog>>) {
  await showPasswordTab(wrapper)
  await wrapper.find('#garmin-username').setValue(' rider ')
  await wrapper.find('#garmin-password').setValue('pw')
  await wrapper.find('#stepup-password').setValue('account-pw')
  await wrapper.find('form').trigger('submit')
  linkMutate.mock.calls[0]?.[1].onSuccess?.(linkJob({ status: 'queued' }))
  await nextTick()
}

describe('GarminLoginDialog', () => {
  afterEach(() => {
    // The mocked status refs are shared, so a dialog left mounted would keep reacting.
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  })

  beforeEach(() => {
    vi.clearAllMocks()
    statusData.value = undefined
    statusError.value = false
  })

  it('starts the link with the trimmed credentials and then follows its status', async () => {
    const wrapper = await mountDialog()
    expect(followed.value).toBeNull()

    await startLink(wrapper)

    expect(linkMutate.mock.calls[0]?.[0]).toEqual({
      username: 'rider',
      password: 'pw',
      isCn: false,
      stepUp: passwordStepUp,
    })
    expect(followed.value).toBe('00000000-0000-4000-8000-0000000000a1')
  })

  it('asks for the MFA code only once the status says so', async () => {
    const wrapper = await mountDialog()
    await startLink(wrapper)
    expect(wrapper.find('#garmin-mfa').exists()).toBe(false)

    statusData.value = linkJob({ mfa_required: true })
    await nextTick()

    expect(wrapper.find('#garmin-mfa').exists()).toBe(true)
    await wrapper.find('#garmin-mfa').setValue(' 123456 ')
    await wrapper.find('#garmin-mfa').element.closest('div')?.querySelector('button')?.click()
    expect(mfaMutate.mock.calls[0]?.[0]).toBe('123456')
  })

  it('closes with a success toast when the link completes', async () => {
    const wrapper = await mountDialog()
    await startLink(wrapper)

    statusData.value = linkJob({ status: 'succeeded' })
    await nextTick()

    expect(toastSuccess).toHaveBeenCalledTimes(1)
    expect(wrapper.emitted('update:open')?.slice(-1)[0]).toEqual([false])
    expect(followed.value).toBeNull()
  })

  it.each(['invalid_credentials', 'incorrect_mfa', 'internal'] as const)(
    'reports a %s failure and lets the user retry',
    async (reason) => {
      const wrapper = await mountDialog()
      await startLink(wrapper)

      statusData.value = linkJob({ status: 'failed', error_code: reason })
      await nextTick()

      expect(toastError).toHaveBeenCalledTimes(1)
      expect(followed.value).toBeNull()
      expect(wrapper.emitted('update:open')).toBeUndefined()
    },
  )

  it('stops waiting when the status can no longer be read', async () => {
    const wrapper = await mountDialog()
    await startLink(wrapper)

    statusError.value = true
    await nextTick()

    expect(toastError).toHaveBeenCalledTimes(1)
    expect(followed.value).toBeNull()
  })

  it('stops following when the dialog is closed mid-attempt', async () => {
    const wrapper = await mountDialog()
    await startLink(wrapper)

    await wrapper.setProps({ open: false })

    expect(followed.value).toBeNull()
  })

  describe('personal API key tab', () => {
    it('is the default method and shows the Garmin Connect page link', async () => {
      const wrapper = await mountDialog()

      expect(wrapper.find('#garmin-api-key').exists()).toBe(true)
      expect(wrapper.find('#garmin-username').exists()).toBe(false)
      const link = wrapper.find(
        'a[href="https://connect.garmin.com/app/settings/personalApiToken"]',
      )
      expect(link.attributes('target')).toBe('_blank')
      expect(link.attributes('rel')).toBe('noopener noreferrer')
    })

    it('keeps the submit disabled until a key is entered', async () => {
      const wrapper = await mountDialog()
      const submit = () => wrapper.find('button[type="submit"]')

      expect(submit().attributes('disabled')).toBeDefined()
      await wrapper.find('#garmin-api-key').setValue('key-123')
      await wrapper.find('#stepup-password').setValue('account-pw')
      expect(submit().attributes('disabled')).toBeUndefined()
    })

    it('starts the link with the trimmed key and then follows its status', async () => {
      const wrapper = await mountDialog()
      expect(followed.value).toBeNull()

      await startKeyLink(wrapper)

      expect(apiKeyMutate.mock.calls[0]?.[0]).toEqual({
        apiKey: 'key-123',
        isCn: false,
        stepUp: passwordStepUp,
      })
      expect(linkMutate).not.toHaveBeenCalled()
      expect(followed.value).toBe('00000000-0000-4000-8000-0000000000a1')
    })

    it('points China accounts at connect.garmin.cn without a link', async () => {
      const wrapper = await mountDialog()

      await wrapper.find('input[role="switch"]').setValue(true)

      expect(wrapper.find('a[href*="connect.garmin.com"]').exists()).toBe(false)
      expect(wrapper.text()).toContain('connect.garmin.cn')
    })

    it.each([
      ['invalid_api_key', 'settings.integrations.garmin.invalidApiKey'],
      ['too_many_requests', 'settings.integrations.garmin.tooManyRequests'],
      ['internal', 'settings.integrations.garmin.linkError'],
    ] as const)('reports a %s failure with its own text', async (reason, key) => {
      const wrapper = await mountDialog()
      await startKeyLink(wrapper)

      statusData.value = linkJob({ status: 'failed', error_code: reason })
      await nextTick()

      expect(toastError).toHaveBeenCalledWith(i18n.global.t(key))
      expect(followed.value).toBeNull()
    })

    it('shows the generic error when the start request itself fails', async () => {
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key-123')
      await wrapper.find('#stepup-password').setValue('account-pw')
      await wrapper.find('form').trigger('submit')

      apiKeyMutate.mock.calls[0]?.[1].onError?.(new Error('boom'))

      expect(toastError).toHaveBeenCalledWith(
        i18n.global.t('settings.integrations.garmin.linkError'),
      )
    })

    it('follows the running link job named by a 409', async () => {
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key-123')
      await wrapper.find('#stepup-password').setValue('account-pw')
      await wrapper.find('form').trigger('submit')

      apiKeyMutate.mock.calls[0]?.[1].onError?.(
        new HttpError(409, 'Conflict', null, null, null, [], null, 'running-link-job'),
      )
      await nextTick()

      expect(followed.value).toBe('running-link-job')
      expect(toastError).not.toHaveBeenCalled()
    })

    it('says there were too many attempts on a 429 from the start request', async () => {
      const wrapper = await mountDialog()
      await showPasswordTab(wrapper)
      await wrapper.find('#garmin-username').setValue('rider')
      await wrapper.find('#garmin-password').setValue('pw')
      await wrapper.find('#stepup-password').setValue('account-pw')
      await wrapper.find('form').trigger('submit')
      linkMutate.mock.calls[0]?.[1].onError?.(new HttpError(429, 'Too Many Requests'))

      expect(toastError).toHaveBeenCalledWith(
        i18n.global.t('settings.security.stepUp.tooManyAttempts'),
      )
    })

    it('clears the key when the link succeeds', async () => {
      const wrapper = await mountDialog()
      await startKeyLink(wrapper)

      statusData.value = linkJob({ status: 'succeeded' })
      await nextTick()

      expect((wrapper.find('#garmin-api-key').element as HTMLInputElement).value).toBe('')
    })

    it('clears the key when the dialog is closed', async () => {
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key-123')

      await wrapper.setProps({ open: false })

      expect((wrapper.find('#garmin-api-key').element as HTMLInputElement).value).toBe('')
    })

    it('clears the password when the link succeeds', async () => {
      const wrapper = await mountDialog()
      await startLink(wrapper)

      statusData.value = linkJob({ status: 'succeeded' })
      await nextTick()

      expect((wrapper.find('#garmin-password').element as HTMLInputElement).value).toBe('')
    })
  })

  describe('step-up', () => {
    it('sends the step-up password and MFA code of an MFA user with the key', async () => {
      const wrapper = await mountDialog({ requireMfa: true })
      await wrapper.find('#garmin-api-key').setValue('key-123')
      await wrapper.find('#stepup-password').setValue('account-pw')
      await wrapper.find('#stepup-mfa').setValue('123456')
      await wrapper.find('form').trigger('submit')

      expect(apiKeyMutate.mock.calls[0]?.[0]).toMatchObject({
        stepUp: { currentPassword: 'account-pw', mfaCode: '123456', idpReauth: null },
      })
    })

    it('does not submit before the step-up password is entered', async () => {
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key-123')

      expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()
    })

    it('rejects a key with characters the server refuses, with a message', async () => {
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key 123')
      await wrapper.find('#stepup-password').setValue('account-pw')

      expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()
      expect(wrapper.text()).toContain(
        i18n.global.t('settings.integrations.garmin.apiKeyInvalidCharacters'),
      )
    })

    it('restores only the non-secret context after the identity-provider round trip', async () => {
      const wrapper = await mountDialog({
        requirePassword: false,
        reauth: { ticket: 't', codeVerifier: 'v' },
        restoredContext: { method: 'password', username: 'rider', isCn: true },
      })

      await nextTick()
      expect((wrapper.find('#garmin-username').element as HTMLInputElement).value).toBe('rider')
      expect((wrapper.find('#garmin-password').element as HTMLInputElement).value).toBe('')
      expect((wrapper.find('input[role="switch"]').element as HTMLInputElement).checked).toBe(true)
      await wrapper.find('#garmin-password').setValue('pw')
      await wrapper.find('form').trigger('submit')
      expect(linkMutate.mock.calls[0]?.[0]).toMatchObject({
        username: 'rider',
        isCn: true,
        stepUp: { currentPassword: null, idpReauth: { ticket: 't', codeVerifier: 'v' } },
      })
    })

    it('carries the method, username and region, never a secret, into the identity-provider sign-in', async () => {
      const wrapper = await mountDialog({ requirePassword: false })
      await showPasswordTab(wrapper)
      await wrapper.find('#garmin-username').setValue('rider')
      await wrapper.find('#garmin-password').setValue('pw')

      const section = wrapper.findComponent({ name: 'IdpStepUpSection' })
      expect(JSON.stringify(section.props('pendingContext'))).not.toContain('pw')
      expect(section.props('pendingContext')).toEqual({
        method: 'password',
        username: 'rider',
        isCn: false,
      })
    })

    it('says the credentials were refused when the step-up is', async () => {
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key-123')
      await wrapper.find('#stepup-password').setValue('wrong')
      await wrapper.find('form').trigger('submit')

      apiKeyMutate.mock.calls[0]?.[1].onError?.(
        new HttpError(403, 'Forbidden', null, 'urn:endurain:error:step-up-failed'),
      )

      expect(toastError).toHaveBeenCalledWith(
        i18n.global.t('settings.security.linked.invalidCredentials'),
      )
      expect(followed.value).toBeNull()
    })

    it('hands an identity-provider challenge to its handler without another toast', async () => {
      handleIdpChallenge.mockReturnValueOnce(true)
      const wrapper = await mountDialog()
      await wrapper.find('#garmin-api-key').setValue('key-123')
      await wrapper.find('#stepup-password').setValue('pw')
      await wrapper.find('form').trigger('submit')

      apiKeyMutate.mock.calls[0]?.[1].onError?.(new HttpError(403, 'Forbidden'))

      expect(handleIdpChallenge).toHaveBeenCalled()
      expect(toastError).not.toHaveBeenCalled()
    })
  })
})
