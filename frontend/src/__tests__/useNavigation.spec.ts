import { describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { defineComponent } from 'vue'

import i18n from '@/i18n'
import { useNavigation } from '@/components/layout/useNavigation'

vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))

function primaryLinks() {
  let links: ReturnType<typeof useNavigation>['primaryLinks'] | undefined
  mount(
    defineComponent({
      setup() {
        links = useNavigation().primaryLinks
        return () => null
      },
    }),
    { global: { plugins: [i18n] } },
  )
  return links!.value
}

describe('useNavigation', () => {
  it('links Training straight to its section, whose sidebar lists the zones', () => {
    const training = primaryLinks().find((link) => link.name === 'training')

    expect(training?.label).toBe('Training')
    expect(training?.children).toBeUndefined()
  })

  it('leaves gear to the settings', () => {
    expect(primaryLinks().map((link) => link.name)).toEqual([
      'activities',
      'calendar',
      'health',
      'training',
      'search',
    ])
  })
})
