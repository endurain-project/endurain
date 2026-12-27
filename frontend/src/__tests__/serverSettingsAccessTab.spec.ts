import { defineComponent, h, reactive, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { SETTINGS_SEARCH_ENTRIES } from '@/features/serverSettings/searchIndex'
import AccessTab from '@/features/serverSettings/components/tabs/AccessTab.vue'
import {
  provideServerSettingsForm,
  type ServerSettingsFormContext,
} from '@/features/serverSettings/composables/useServerSettingsForm'

/**
 * Mounts the access tab with a minimal form context.
 *
 * @param idleEnabled - Whether the idle timeout switch is on.
 * @returns The mounted wrapper.
 */
function mountAccessTab(idleEnabled: boolean) {
  const context = {
    values: reactive({
      passwordLengthRegularUsers: 15,
      passwordLengthAdminUsers: 15,
      passwordBreachCheckEnabled: false,
      requireMfa: 'off',
      sessionIdleTimeoutEnabled: idleEnabled,
      sessionIdleTimeoutHours: '24',
      sessionAbsoluteTimeoutHours: '720',
      apiKeyMaxLifetimeDays: '365',
      defaultActivityVisibility: 'private',
      defaultDiscoverable: true,
    }),
    errors: reactive({}),
    isSubmitting: ref(false),
    handleSubmit: vi.fn<() => void>(),
    handleBlur: vi.fn<() => void>(),
    envVar: () => undefined,
    envHint: () => undefined,
    envNames: () => [],
  } as unknown as ServerSettingsFormContext
  const Host = defineComponent({
    setup() {
      provideServerSettingsForm(context)
      return () => h(AccessTab)
    },
  })
  return mount(Host, { global: { plugins: [i18n] } })
}

describe('AccessTab session timeouts', () => {
  it('keeps the absolute timeout editable while the idle timeout switch is off', () => {
    const wrapper = mountAccessTab(false)

    expect(
      wrapper.get('[data-setting="session-absolute-hours"] input').attributes('disabled'),
    ).toBeUndefined()
    expect(
      wrapper.get('[data-setting="session-idle-hours"] input').attributes('disabled'),
    ).toBeDefined()
  })

  it('enables the idle timeout input when the switch is on', () => {
    const wrapper = mountAccessTab(true)

    expect(
      wrapper.get('[data-setting="session-idle-hours"] input').attributes('disabled'),
    ).toBeUndefined()
  })
})

describe('AccessTab API key lifetime', () => {
  it('shows the maximum API key lifetime among the session settings', () => {
    const wrapper = mountAccessTab(false)

    const input = wrapper.get('[data-setting="session-api-key-days"] input')
    expect((input.element as HTMLInputElement).value).toBe('365')
    expect(input.attributes('disabled')).toBeUndefined()
  })
})

describe('AccessTab password policy', () => {
  it('offers only the two minimum-length controls, from 8 to 128', () => {
    const wrapper = mountAccessTab(true)

    expect(wrapper.find('[data-setting="password-type"]').exists()).toBe(false)
    for (const setting of ['password-length-regular', 'password-length-admin']) {
      const options = wrapper.findAll(`[data-setting="${setting}"] option`)
      expect(options[0]?.text()).toBe('8')
      expect(options[options.length - 1]?.text()).toBe('128')
    }
  })
  it('offers the breached-password check and says what it sends', () => {
    const wrapper = mountAccessTab(true)

    expect(wrapper.find('[data-setting="password-breach-check"]').exists()).toBe(true)
    expect(wrapper.get('[data-setting="section-password"]').text()).toContain('haveibeenpwned.com')
  })
})

describe('AccessTab privacy defaults for new accounts', () => {
  it('starts from the saved values', () => {
    const wrapper = mountAccessTab(false)

    const visibility = wrapper.get('[data-setting="privacy-default-visibility"] select')
    expect((visibility.element as HTMLSelectElement).value).toBe('private')
    const discoverable = wrapper.get('[data-setting="privacy-default-discoverable"] input')
    expect((discoverable.element as HTMLInputElement).checked).toBe(true)
  })

  it('says that existing accounts keep their settings', () => {
    const wrapper = mountAccessTab(false)

    expect(wrapper.get('[data-setting="section-privacy-defaults"]').text()).toContain(
      'Existing accounts keep theirs',
    )
  })

  it('shows every default the search can jump to', () => {
    const wrapper = mountAccessTab(false)

    const entries = SETTINGS_SEARCH_ENTRIES.filter(
      (entry) => entry.sectionId === 'section-privacy-defaults',
    )
    expect(entries).toHaveLength(16)
    for (const entry of entries) {
      expect(wrapper.find(`[data-setting="${entry.id}"]`).exists()).toBe(true)
    }
  })
})

describe('AccessTab MFA requirement', () => {
  it('offers off, administrators and everyone, starting from the saved value', () => {
    const wrapper = mountAccessTab(false)

    const select = wrapper.get('[data-setting="require-mfa"] select')
    expect(
      wrapper.findAll('[data-setting="require-mfa"] option').map((o) => o.attributes('value')),
    ).toEqual(['off', 'administrators', 'everyone'])
    expect((select.element as HTMLSelectElement).value).toBe('off')
  })

  it('says what the requirement does to an account without MFA', () => {
    const wrapper = mountAccessTab(false)

    expect(wrapper.get('[data-setting="section-mfa"]').text()).toContain(
      'set up two-step verification',
    )
  })

  it('can be searched', () => {
    expect(SETTINGS_SEARCH_ENTRIES.some((entry) => entry.id === 'require-mfa')).toBe(true)
  })
})
