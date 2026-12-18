import { describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { defineComponent } from 'vue'

import i18n from '@/i18n'
import { useNavigation } from '@/composables/useNavigation'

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
  it('lists Thresholds and Zones under Training', () => {
    const training = primaryLinks().find((link) => link.name === 'training')

    expect(training?.children?.map((child) => [child.name, child.label])).toEqual([
      ['training-thresholds', 'Thresholds'],
      ['training-zones', 'Zones'],
    ])
  })
})
