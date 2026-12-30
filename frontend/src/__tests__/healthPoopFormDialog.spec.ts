import { describe, expect, it, vi } from 'vitest'

import { mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import { authedPinia } from './fixtures/authedPinia'
import HealthPoopFormDialog from '@/features/health/components/HealthPoopFormDialog.vue'

vi.mock('@/services/http', () => ({
  apiFetch: vi.fn<typeof apiFetch>(),
  HttpError: class extends Error {},
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

describe('HealthPoopFormDialog', () => {
  it('describes every Bristol type in its option', () => {
    const wrapper = mount(HealthPoopFormDialog, {
      props: { open: true },
      global: {
        plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]],
        stubs: {
          Dialog: passthrough,
          DialogContent: passthrough,
          DialogHeader: passthrough,
          DialogTitle: passthrough,
          DialogDescription: passthrough,
          DialogFooter: passthrough,
        },
      },
    })

    const options = wrapper
      .findAll('option')
      .filter((option) => option.attributes('value')?.startsWith('type_'))
      .map((option) => [option.attributes('value'), option.text()])

    expect(options).toEqual([
      ['type_1', 'Bristol 1: Separate hard lumps'],
      ['type_2', 'Bristol 2: Lumpy, sausage-shaped'],
      ['type_3', 'Bristol 3: Sausage-shaped with cracks'],
      ['type_4', 'Bristol 4: Smooth, soft sausage'],
      ['type_5', 'Bristol 5: Soft blobs with clear edges'],
      ['type_6', 'Bristol 6: Mushy, ragged edges'],
      ['type_7', 'Bristol 7: Liquid, no solid pieces'],
    ])
  })
})
