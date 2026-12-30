import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'

import type { PrivacySettings } from '@/features/auth/types'

import i18n from '@/i18n'
import PrivacySettingsCard from '@/features/profile/components/PrivacySettingsCard.vue'

const mutateAsync = vi.hoisted(() => vi.fn<(privacy: PrivacySettings) => Promise<void>>())

vi.mock('@/composables/useToasts', () => ({
  useToasts: () => ({
    success: vi.fn<(message: string) => void>(),
    error: vi.fn<(message: string) => void>(),
  }),
}))
vi.mock('@/features/profile/composables/useProfile', () => ({
  useUpdatePrivacyMutation: () => ({ mutateAsync, isPending: ref(false) }),
  useUpdateExistingActivitiesVisibilityMutation: () => ({
    mutateAsync: vi.fn<() => Promise<void>>(),
    isPending: ref(false),
  }),
}))

const privacy: PrivacySettings = {
  version: 1,
  defaultActivityVisibility: 'private',
  hideStartTime: false,
  hideLocation: false,
  hideMap: false,
  hideHr: false,
  hidePower: false,
  hideCadence: false,
  hideElevation: false,
  hideSpeed: false,
  hidePace: false,
  hideLaps: false,
  hideWorkoutSetsSteps: false,
  hideGear: false,
  hidePhotos: false,
  hideCalories: false,
  discoverable: true,
  goalCompletionsShared: false,
  streakShared: false,
}

afterEach(() => {
  vi.clearAllMocks()
})

describe('PrivacySettingsCard', () => {
  it.each([
    ['the search opt-out', 'find me in search', 'discoverable', true],
    ['sharing completed goals', 'when I complete a goal', 'goalCompletionsShared', false],
    ['sharing the weekly streak', 'my weekly streak', 'streakShared', false],
  ])('offers %s and saves the choice', async (_name, label, field, initial) => {
    mutateAsync.mockResolvedValue(undefined)
    const wrapper = mount(PrivacySettingsCard, {
      props: { privacy },
      global: { plugins: [i18n], stubs: { ConfirmDialog: true } },
    })

    const toggle = wrapper
      .findAll<HTMLInputElement>('input[type="checkbox"]')
      .find((input) => input.element.closest('label')?.textContent?.includes(label))
    if (!toggle) {
      throw new Error(`The ${field} switch is missing`)
    }
    expect(toggle.element.checked).toBe(initial)

    await toggle.setValue(!initial)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(mutateAsync).toHaveBeenCalledWith(expect.objectContaining({ [field]: !initial }))
    wrapper.unmount()
  })

  it('titles the hide switches like the field labels and shows no hint as a caption', () => {
    const wrapper = mount(PrivacySettingsCard, {
      props: { privacy },
      global: { plugins: [i18n], stubs: { ConfirmDialog: true } },
    })

    const legend = wrapper.get('fieldset legend')
    expect(legend.text()).toBe(i18n.global.t('settings.profile.privacy.hideTitle'))
    expect(legend.classes()).toEqual(
      expect.arrayContaining(wrapper.get('[data-slot="label"]').classes()),
    )
    expect(wrapper.find('.text-caption').exists()).toBe(false)
    wrapper.unmount()
  })
})
