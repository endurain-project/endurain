import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch } from '@/services/http'
import i18n from '@/i18n'
import TrainingView from '@/features/training/views/TrainingView.vue'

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

const base = {
  user_id: '00000000-0000-4000-8000-000000000007',
  version: 1,
  sport: null,
}

/** Serves the list and effective routes the page reads. */
function serve(items: unknown[], effective: Record<string, unknown>) {
  vi.mocked(apiFetch).mockImplementation((path: string) =>
    Promise.resolve(
      path.startsWith('/training/thresholds/effective')
        ? { date: '2026-03-10', ...effective }
        : { items, next: null },
    ),
  )
}

async function mountView() {
  const wrapper = mount(TrainingView, {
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

describe('TrainingView', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it('labels where each value in use came from', async () => {
    serve([], {
      max_hr: { value: 185, source: 'estimated', as_of: '2026-03-10' },
      resting_hr: { value: 51.5, source: 'measured', as_of: '2026-03-09' },
      ftp: null,
    })

    const text = (await mountView()).text()

    expect(text).toContain('Estimated from your age')
    expect(text).toContain('Measured from sleep')
    expect(text).toContain('Not set')
    expect(text).toContain('51.5')
  })

  it('shows the row that has started, and a later row only when it is the only one', async () => {
    serve(
      [
        { ...base, id: 'a', metric: 'max_hr', value: 180, effective_from: '2000-01-01' },
        { ...base, id: 'b', metric: 'max_hr', value: 190, effective_from: '2999-01-01' },
        { ...base, id: 'c', metric: 'threshold_hr', value: 170, effective_from: '2999-01-01' },
      ],
      {},
    )

    const text = (await mountView()).text()

    expect(text).toContain('180 bpm')
    expect(text).not.toContain('190 bpm')
    expect(text).toContain('170 bpm')
  })

  it('shows a value in use for all sports only for the metrics that can have one', async () => {
    serve(
      [
        {
          ...base,
          id: 'f',
          metric: 'ftp',
          sport: 'bike',
          value: 250,
          effective_from: '2000-01-01',
        },
      ],
      {},
    )

    const text = (await mountView()).text()

    // Max, resting and threshold heart rate can hold a value for all sports; FTP, threshold pace and CSS are
    // recorded per sport, so their value in use is the one each sport shows.
    expect(text.split(i18n.global.t('training.card.inUse')).length - 1).toBe(3)
    expect(text).toContain('250 W')
  })

  it('shows the error state when a read fails', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const wrapper = await mountView()

    expect(wrapper.text()).toContain(i18n.global.t('training.error.title'))
  })
})
