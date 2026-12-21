import { afterEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'

import { mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createPinia } from 'pinia'

import type { IdpStepUpResume } from '@/features/security/composables/useIdpStepUp'

import i18n from '@/i18n'
import GarminCard from '@/features/integrations/components/GarminCard.vue'

type LinkMethod = 'password' | 'personal_api_key' | null

/** Passthrough stub that renders its slot in place. */
const passthrough = { template: '<div><slot /></div>' }

const mounted: VueWrapper[] = []

function mountCard(
  props: { linked: boolean; linkMethod: LinkMethod },
  resume: IdpStepUpResume | null = null,
) {
  const wrapper = mount(GarminCard, {
    props: { ...props, resume },
    global: {
      plugins: [createPinia(), i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      // Render the menu inline so its items are queryable without the reka-ui portal.
      stubs: {
        DropdownMenu: passthrough,
        DropdownMenuContent: passthrough,
        DropdownMenuTrigger: passthrough,
        DropdownMenuSeparator: { template: '<hr />' },
        DropdownMenuItem: { template: '<div role="menuitem"><slot /></div>' },
      },
    },
  })
  mounted.push(wrapper)
  return wrapper
}

/** The labels of the options menu items. */
function menuLabels(wrapper: ReturnType<typeof mountCard>): string[] {
  return wrapper.findAll('[role="menuitem"]').map((item) => item.text())
}

describe('GarminCard', () => {
  afterEach(() => {
    mounted.splice(0).forEach((wrapper) => wrapper.unmount())
  })

  it('shows a password link and keeps the gear action', () => {
    const wrapper = mountCard({ linked: true, linkMethod: 'password' })

    expect(wrapper.get('[data-testid="garmin-link-method"]').text()).toBe(
      'Linked with username and password',
    )
    expect(wrapper.text()).not.toContain('not available with a personal API key')
    expect(menuLabels(wrapper)).toContain('Retrieve gear')
  })

  it('shows a personal API key link, says what it cannot sync and hides the gear action', () => {
    const wrapper = mountCard({ linked: true, linkMethod: 'personal_api_key' })

    expect(wrapper.get('[data-testid="garmin-link-method"]').text()).toBe(
      'Linked with a personal API key',
    )
    expect(wrapper.text()).toContain(
      'Gear, sleep stages and skin temperature are not available with a personal API key.',
    )
    const labels = menuLabels(wrapper)
    expect(labels).toContain('Retrieve activities')
    expect(labels).not.toContain('Retrieve gear')
  })

  it('shows no link method while not linked', () => {
    const wrapper = mountCard({ linked: false, linkMethod: null })

    expect(wrapper.find('[data-testid="garmin-link-method"]').exists()).toBe(false)
  })

  it('reopens the connect dialog with the sign-in proof and only the non-secret context after the identity-provider return', async () => {
    const wrapper = mountCard(
      { linked: false, linkMethod: null },
      {
        action: 'garmin_link',
        reauth: { ticket: 't', codeVerifier: 'v' },
        pending: { method: 'password', username: 'rider', isCn: false },
      },
    )
    await nextTick()

    const dialog = wrapper.findComponent({ name: 'GarminLoginDialog' })
    expect(dialog.props('open')).toBe(true)
    expect(dialog.props('reauth')).toEqual({ ticket: 't', codeVerifier: 'v' })
    expect(dialog.props('restoredContext')).toEqual({
      method: 'password',
      username: 'rider',
      isCn: false,
    })
  })
})
