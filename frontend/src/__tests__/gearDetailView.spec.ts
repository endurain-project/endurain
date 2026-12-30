import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, shallowMount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import type { Gear } from '@/features/gears/types'

import { apiFetch } from '@/services/http'
import { queryKeys } from '@/services/queryKeys'
import i18n from '@/i18n'
import { PageHeader } from '@/components/ui/page-header'
import GearDetailView from '@/features/gears/views/GearDetailView.vue'

const { route } = vi.hoisted(() => ({ route: { params: {} as Record<string, unknown> } }))

vi.mock('vue-router', () => ({
  RouterLink: { template: '<a><slot /></a>' },
  useRoute: () => route,
  useRouter: () => ({ push: vi.fn<(to: unknown) => Promise<void>>() }),
}))
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

async function mountView() {
  const wrapper = mount(GearDetailView, {
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]] },
  })
  await flushPromises()
  return wrapper
}

describe('GearDetailView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows the not-found state without a request when the id is not a UUID', async () => {
    route.params = { id: '5' }

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('gears.detail.notFoundTitle'))
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('keeps the gear the edit form was opened with when a newer copy arrives', async () => {
    const id = '00000000-0000-4000-8000-000000000011'
    route.params = { id }
    const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
    const gear: Gear = {
      id,
      userId: '00000000-0000-4000-8000-000000000009',
      gearType: 'bike',
      nickname: 'Road',
      brand: null,
      model: null,
      active: true,
      acquiredOn: null,
      initialKms: null,
      purchaseValue: null,
      stravaGearId: null,
      garminConnectGearId: null,
      version: 1,
    }
    queryClient.setQueryData(queryKeys.gears.detail(id), gear)
    const wrapper = shallowMount(GearDetailView, {
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient }]],
        stubs: { PageHeader: false, Button: false, Primitive: false },
      },
    })
    await flushPromises()
    await wrapper
      .getComponent(PageHeader)
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('gears.actions.edit'))!
      .trigger('click')

    queryClient.setQueryData(queryKeys.gears.detail(id), { ...gear, version: 2 })
    await flushPromises()

    expect(wrapper.getComponent({ name: 'GearInfoCard' }).props('gear')).toMatchObject({
      version: 2,
    })
    expect(wrapper.getComponent({ name: 'GearFormDialog' }).props('gear')).toEqual(gear)
  })
})
