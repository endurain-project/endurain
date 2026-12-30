import { defineComponent, h } from 'vue'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { StepUpInput } from '@/features/security/types'
import type { ServerSettings, ServerSettingsUpdate } from '@/features/serverSettings/types'

import i18n from '@/i18n'
import { useToasts } from '@/composables/useToasts'
import GeneralTab from '@/features/serverSettings/components/tabs/GeneralTab.vue'
import {
  provideServerSettingsForm,
  useServerSettingsForm,
} from '@/features/serverSettings/composables/useServerSettingsForm'
import { HttpError } from '@/services/http'

const mutateAsync =
  vi.fn<
    (variables: {
      settings: ServerSettingsUpdate
      stepUp: StepUpInput | null
    }) => Promise<ServerSettings>
  >()
const STEP_UP: StepUpInput = { currentPassword: 'admin-pw', mfaCode: null, idpReauth: null }

vi.mock('@/features/serverSettings/composables/useServerSettings', async (importOriginal) => ({
  ...(await importOriginal<
    typeof import('@/features/serverSettings/composables/useServerSettings')
  >()),
  useUpdateServerSettingsMutation: () => ({ mutateAsync }),
}))

/** Loaded server settings, overridable per case. */
function makeSettings(overrides: Partial<ServerSettings> = {}): ServerSettings {
  return {
    id: 1,
    version: 3,
    units: 'metric',
    currency: 'euro',
    numRecordsPerPage: 25,
    publicShareableLinks: false,
    publicShareableLinksUserInfo: false,
    loginPhotoSet: false,
    signupEnabled: false,
    signupSsoEnabled: false,
    signupRequireAdminApproval: true,
    signupRequireEmailVerification: true,
    ssoEnabled: false,
    localLoginEnabled: true,
    ssoAutoRedirect: false,
    tileserverUrl: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    tileserverAttribution: '© OpenStreetMap',
    tileserverApiKeySet: false,
    tileserverRegenerateThumbnailsOnChange: false,
    mapBackgroundColor: '#dddddd',
    passwordLengthRegularUsers: 15,
    passwordLengthAdminUsers: 15,
    passwordBreachCheckEnabled: false,
    requireMfa: 'off',
    geocodingService: 'nominatim',
    geocodingHost: null,
    geocodingPath: null,
    geocodingUseHttps: true,
    geocodingRateLimit: 1,
    geocodingApiKeyHeader: null,
    sessionIdleTimeoutEnabled: false,
    sessionIdleTimeoutHours: 1,
    sessionAbsoluteTimeoutHours: 720,
    accessTokenExpireMinutes: 15,
    refreshTokenExpireDays: 7,
    apiKeyMaxLifetimeDays: 365,
    readNotificationRetentionDays: 90,
    bulkImportFolderScanEnabled: false,
    activityPhotosWebpEnabled: false,
    defaultActivityVisibility: 'private',
    defaultHideActivityStartTime: false,
    defaultHideActivityLocation: false,
    defaultHideActivityMap: false,
    defaultHideActivityHr: false,
    defaultHideActivityPower: false,
    defaultHideActivityCadence: false,
    defaultHideActivityElevation: false,
    defaultHideActivitySpeed: false,
    defaultHideActivityPace: false,
    defaultHideActivityLaps: false,
    defaultHideActivityWorkoutSetsSteps: false,
    defaultHideActivityGear: false,
    defaultHideActivityPhotos: false,
    defaultHideActivityCalories: false,
    defaultDiscoverable: true,
    defaultGoalCompletionsShared: false,
    defaultStreakShared: false,
    activityFileRetention: 'forever',
    activityFileRetentionDays: 365,
    geocodingApiKeySet: false,
    stepUpFields: ['publicShareableLinksUserInfo', 'requireMfa'],
    logsViewerEnabled: false,
    adminConsoleUrl: null,
    ...overrides,
  }
}

/**
 * Mounts the general tab inside the real server settings form.
 *
 * @param settings - The loaded settings the form starts from.
 * @returns The mounted wrapper.
 */
function mountGeneralTab(settings: ServerSettings = makeSettings()) {
  let form: ReturnType<typeof useServerSettingsForm> | undefined
  const Host = defineComponent({
    setup() {
      form = useServerSettingsForm({ settings, templates: [] })
      provideServerSettingsForm(form)
      return () => h(GeneralTab)
    },
  })
  const wrapper = mount(Host, {
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
  })
  if (!form) {
    throw new Error('the form was not created')
  }
  return { wrapper, form }
}

describe('GeneralTab audit trail retention', () => {
  beforeEach(() => {
    mutateAsync.mockReset()
    mutateAsync.mockResolvedValue(makeSettings())
  })

  it('waits for the step-up, then saves it, when the MFA requirement changes', async () => {
    const { wrapper, form } = mountGeneralTab()

    form.values.requireMfa = 'everyone'
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mutateAsync).not.toHaveBeenCalled()
    expect(form.isStepUpOpen.value).toBe(true)

    await form.confirmStepUp(STEP_UP)

    expect(mutateAsync.mock.calls[0]?.[0].stepUp).toEqual(STEP_UP)
    expect(mutateAsync.mock.calls[0]?.[0].settings).toMatchObject({ requireMfa: 'everyone' })
  })

  it('waits for the step-up when public links start showing the owner', async () => {
    const { wrapper, form } = mountGeneralTab()

    form.values.publicShareableLinksUserInfo = true
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mutateAsync).not.toHaveBeenCalled()
    expect(form.isStepUpOpen.value).toBe(true)
  })

  it('waits for the step-up only for the settings the server lists', async () => {
    const { wrapper, form } = mountGeneralTab(makeSettings({ stepUpFields: ['ssoEnabled'] }))

    form.values.publicShareableLinksUserInfo = true
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(form.isStepUpOpen.value).toBe(false)
    expect(mutateAsync).toHaveBeenCalledOnce()
  })

  it('waits for the step-up, then saves it, when the original files stop being kept forever', async () => {
    const { wrapper, form } = mountGeneralTab(
      makeSettings({ stepUpFields: ['activityFileRetention', 'activityFileRetentionDays'] }),
    )

    await wrapper.get('[data-setting="retention-activity-files"] select').setValue('none')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mutateAsync).not.toHaveBeenCalled()
    expect(form.isStepUpOpen.value).toBe(true)

    await form.confirmStepUp(STEP_UP)

    expect(mutateAsync.mock.calls[0]?.[0].settings).toMatchObject({ activityFileRetention: 'none' })
  })

  it('saves the scan of the import folders without a step-up', async () => {
    const { wrapper, form } = mountGeneralTab()

    await wrapper.get('[data-setting="bulk-import-folder-scan"] input').setValue(true)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(form.isStepUpOpen.value).toBe(false)
    expect(mutateAsync.mock.calls[0]?.[0].settings).toMatchObject({
      bulkImportFolderScanEnabled: true,
    })
  })

  it('takes the number of days only while the files are kept for a number of days', async () => {
    const { wrapper } = mountGeneralTab()
    const days = (): HTMLInputElement =>
      wrapper.get<HTMLInputElement>('[data-setting="retention-activity-files-days"] input').element

    expect(days().disabled).toBe(true)

    await wrapper.get('[data-setting="retention-activity-files"] select').setValue('days')

    expect(days().disabled).toBe(false)
  })

  it('warns that the files already stored are deleted, and that it cannot be undone', async () => {
    const { wrapper } = mountGeneralTab()
    const retention = wrapper.get('[data-setting="section-retention"]')

    expect(retention.text()).not.toContain('cannot be undone')

    await wrapper.get('[data-setting="retention-activity-files"] select').setValue('none')

    expect(retention.text()).toContain('already stored are deleted at the next daily run')
    expect(retention.text()).toContain('cannot be undone')
  })

  it('refuses a number of days outside 1 to 3650', async () => {
    const { wrapper, form } = mountGeneralTab(makeSettings({ stepUpFields: [] }))

    await wrapper.get('[data-setting="retention-activity-files"] select').setValue('days')
    await wrapper.get('[data-setting="retention-activity-files-days"] input').setValue('0')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(mutateAsync).not.toHaveBeenCalled()
    expect(form.errors.value.activityFileRetentionDays).toBeTruthy()
  })

  it('saves a change to a setting that is not security-relevant without a step-up', async () => {
    const { wrapper, form } = mountGeneralTab()

    await wrapper.get('[data-setting="general-num-records"] select').setValue(50)
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(form.isStepUpOpen.value).toBe(false)
    expect(mutateAsync).toHaveBeenCalledOnce()
    expect(mutateAsync.mock.calls[0]?.[0]).toMatchObject({
      stepUp: null,
      settings: { numRecordsPerPage: 50 },
    })
  })

  it('keeps the step-up dialog open when the step-up is refused', async () => {
    mutateAsync.mockRejectedValue(
      new HttpError(403, 'Forbidden', undefined, 'urn:endurain:error:step-up-failed'),
    )
    const { wrapper, form } = mountGeneralTab()

    form.values.requireMfa = 'everyone'
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await form.confirmStepUp(STEP_UP)

    expect(form.isStepUpOpen.value).toBe(true)
  })

  it('reports a stale copy when the save is refused with 412', async () => {
    mutateAsync.mockRejectedValue(new HttpError(412, 'Precondition Failed'))
    const { wrapper, form } = mountGeneralTab()

    form.values.requireMfa = 'everyone'
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    await form.confirmStepUp(STEP_UP)

    const { toasts } = useToasts()
    expect(toasts.value[toasts.value.length - 1]).toMatchObject({
      kind: 'error',
      message: i18n.global.t('settings.server.staleError'),
    })
  })
})

describe('GeneralTab activity photos as WebP', () => {
  enableAutoUnmount(afterEach)

  beforeEach(() => {
    mutateAsync.mockReset()
    mutateAsync.mockResolvedValue(makeSettings({ activityPhotosWebpEnabled: true }))
  })

  const SWITCH = '[data-setting="activity-photos-webp"] input'

  /** The open warning, which is rendered outside the form. */
  function dialog(): HTMLElement | null {
    return document.querySelector<HTMLElement>('[role="dialog"]')
  }

  /**
   * Clicks a button of the open warning.
   *
   * @param label - The visible label of the button.
   */
  async function clickInDialog(label: string): Promise<void> {
    const button = [...(dialog()?.querySelectorAll('button') ?? [])].find(
      (candidate) => candidate.textContent?.trim() === label,
    )
    if (!button) {
      throw new Error(`the warning has no button "${label}"`)
    }
    button.click()
    await flushPromises()
  }

  it('is off by default and warns that there is no going back when switched on', async () => {
    const { wrapper } = mountGeneralTab()
    expect(wrapper.get<HTMLInputElement>(SWITCH).element.checked).toBe(false)

    await wrapper.get(SWITCH).setValue(true)
    await flushPromises()

    expect(dialog()?.textContent).toContain('There is no going back')
    expect(mutateAsync).not.toHaveBeenCalled()
  })

  it('stays off when the warning is dismissed', async () => {
    const { wrapper, form } = mountGeneralTab()

    await wrapper.get(SWITCH).setValue(true)
    await flushPromises()
    await clickInDialog('Cancel')

    expect(dialog()).toBeNull()
    expect(form.values.activityPhotosWebpEnabled).toBe(false)
    expect(wrapper.get<HTMLInputElement>(SWITCH).element.checked).toBe(false)
  })

  it('is saved, with the step-up, only after the warning is confirmed and the form submitted', async () => {
    const { wrapper, form } = mountGeneralTab(
      makeSettings({ stepUpFields: ['activityPhotosWebpEnabled'] }),
    )

    await wrapper.get(SWITCH).setValue(true)
    await flushPromises()
    await clickInDialog('Switch on')

    expect(dialog()).toBeNull()
    expect(form.values.activityPhotosWebpEnabled).toBe(true)
    expect(mutateAsync).not.toHaveBeenCalled()

    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(form.isStepUpOpen.value).toBe(true)
    await form.confirmStepUp(STEP_UP)

    expect(mutateAsync.mock.calls[0]?.[0].settings).toMatchObject({
      activityPhotosWebpEnabled: true,
    })
  })

  it('can be switched back off without a warning before it is saved', async () => {
    const { wrapper, form } = mountGeneralTab()
    await wrapper.get(SWITCH).setValue(true)
    await flushPromises()
    await clickInDialog('Switch on')

    await wrapper.get(SWITCH).setValue(false)
    await flushPromises()

    expect(dialog()).toBeNull()
    expect(form.values.activityPhotosWebpEnabled).toBe(false)
  })

  it('cannot be switched off once it is saved, and says why', () => {
    const { wrapper } = mountGeneralTab(makeSettings({ activityPhotosWebpEnabled: true }))

    const input = wrapper.get<HTMLInputElement>(SWITCH).element
    expect(input.checked).toBe(true)
    expect(input.disabled).toBe(true)
    expect(wrapper.text()).toContain('This cannot be switched off')
  })
})
