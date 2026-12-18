import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import TrainingZonesView from '@/features/training/views/TrainingZonesView.vue'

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
  useCurrentUser: () => ({ data: ref({ units: 'metric' }) }),
}))

async function mountView(options: { attachTo?: HTMLElement } = {}) {
  const wrapper = mount(TrainingZonesView, {
    ...options,
    global: {
      plugins: [
        i18n,
        [
          VueQueryPlugin,
          { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
        ],
      ],
    },
  })
  await flushPromises()
  return wrapper
}

describe('TrainingZonesView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('shows its own title and one card per zone kind', async () => {
    vi.mocked(apiFetch).mockImplementation((path: string) =>
      Promise.resolve(
        path.startsWith('/training/zone-sets/effective')
          ? {
              date: '2026-03-10',
              method: 'percent_max_hr',
              edges_percent: [60, 70, 80, 90],
              is_default: true,
              zone_set_id: null,
              edges: null,
            }
          : { items: [], next: null },
      ),
    )

    const wrapper = await mountView()

    expect(wrapper.get('h1').text()).toBe(i18n.global.t('training.zones.title'))
    expect(wrapper.text()).toContain(i18n.global.t('training.zones.subtitle'))
    expect(wrapper.findAll('section').length).toBeGreaterThanOrEqual(3)
  })

  it.each([
    [null, 'heart_rate', i18n.global.t('training.zones.reset.bodyAll')],
    [
      'run',
      'power',
      i18n.global.t('training.zones.reset.bodySport', {
        sport: i18n.global.t('training.sports.run'),
      }),
    ],
  ] as const)('says what replaces a %s %s set when it is reset', async (sport, kind, body) => {
    const method = kind === 'power' ? 'percent_ftp' : 'percent_max_hr'
    vi.mocked(apiFetch).mockImplementation((path: string) =>
      Promise.resolve(
        path.startsWith('/training/zone-sets/effective')
          ? { date: '2026-03-10' }
          : {
              items: [
                {
                  id: '00000000-0000-4000-8000-000000000001',
                  user_id: '00000000-0000-4000-8000-000000000007',
                  version: 1,
                  kind,
                  sport,
                  method,
                  edges_percent: [60, 70, 80, 90],
                },
              ],
              next: null,
            },
      ),
    )
    const wrapper = await mountView({ attachTo: document.body })

    const reset = wrapper
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('training.zones.card.reset'))
    await reset!.trigger('click')
    await flushPromises()

    expect(document.body.textContent).toContain(body)
    wrapper.unmount()
  })

  it('shows the error state when the zone sets fail to load', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.zones.error.title'))
  })
})
