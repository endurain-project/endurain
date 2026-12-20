import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { ref } from 'vue'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import { useToasts } from '@/composables/useToasts'
import { queryKeys } from '@/services/queryKeys'
import TrainingLoadSettingsCard from '@/features/training/components/TrainingLoadSettingsCard.vue'
import { mapTrainingLoadSettings } from '@/features/training/services/load'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

/** The sports the card offers, in display order. */
const OFFERED_SPORTS = ['run', 'bike', 'swim'] as const

/** Serves the stored settings, and answers a write with `write`. */
function serve(
  stored: { heart_rate_first_sports: string[]; version: number },
  write: () => Promise<unknown> = () => Promise.reject(new Error('unexpected write')),
) {
  vi.mocked(apiFetch).mockImplementation((_path: string, options?: RequestInit) =>
    options?.method === 'PUT' ? write() : Promise.resolve(stored),
  )
}

/** The writes sent, with their parsed body. */
function writes() {
  return vi
    .mocked(apiFetch)
    .mock.calls.filter(([, options]) => options?.method === 'PUT')
    .map(([path, options]) => ({
      path,
      headers: options?.headers,
      body: JSON.parse(options?.body as string) as unknown,
    }))
}

async function mountCard() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(TrainingLoadSettingsCard, {
    global: { plugins: [i18n, [VueQueryPlugin, { queryClient }]] },
  })
  await flushPromises()
  const input = (sport: (typeof OFFERED_SPORTS)[number]) =>
    wrapper.findAll<HTMLInputElement>('input[role="switch"]')[OFFERED_SPORTS.indexOf(sport)]!
  return { wrapper, queryClient, input }
}

describe('mapTrainingLoadSettings', () => {
  it('maps the sports and the version', () => {
    expect(mapTrainingLoadSettings({ heart_rate_first_sports: ['run'], version: 3 })).toEqual({
      heartRateFirstSports: ['run'],
      version: 3,
    })
  })
})

describe('TrainingLoadSettingsCard', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    const { toasts, dismiss } = useToasts()
    toasts.value.forEach((toast) => dismiss(toast.id))
  })

  it('shows only the sports with another method than heart rate', async () => {
    serve({ heart_rate_first_sports: [], version: 1 })

    const { wrapper } = await mountCard()

    expect(wrapper.findAll('input[role="switch"]')).toHaveLength(OFFERED_SPORTS.length)
    expect(wrapper.findAll('label').map((label) => label.text())).toEqual(['Run', 'Bike', 'Swim'])
  })

  it('turns on the stored sports', async () => {
    serve({ heart_rate_first_sports: ['swim'], version: 1 })

    const { input } = await mountCard()

    expect(input('swim').element.checked).toBe(true)
    expect(input('run').element.checked).toBe(false)
  })

  it('sends the version read and every stored sport when one is turned on', async () => {
    serve({ heart_rate_first_sports: ['bike', 'swim'], version: 4 }, () =>
      Promise.resolve({ heart_rate_first_sports: ['run', 'bike', 'swim'], version: 5 }),
    )
    const { queryClient, input } = await mountCard()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')

    await input('run').setValue(true)
    await flushPromises()

    expect(writes()).toEqual([
      {
        path: '/training/load/settings',
        headers: { 'If-Match': '"4"' },
        body: { heart_rate_first_sports: ['bike', 'swim', 'run'] },
      },
    ])
    expect(invalidateQueries).toHaveBeenCalledWith(
      expect.objectContaining({ queryKey: queryKeys.training.loads() }),
    )
  })

  it('sends the remaining sports when one is turned off', async () => {
    serve({ heart_rate_first_sports: ['run', 'swim'], version: 2 }, () =>
      Promise.resolve({ heart_rate_first_sports: ['swim'], version: 3 }),
    )
    const { input } = await mountCard()

    await input('run').setValue(false)
    await flushPromises()

    expect(writes()[0]!.body).toEqual({ heart_rate_first_sports: ['swim'] })
  })

  it('sends the version the last write stored when the settings cannot be read again', async () => {
    let reads = 0
    vi.mocked(apiFetch).mockImplementation((_path: string, options?: RequestInit) => {
      if (options?.method === 'PUT') {
        return Promise.resolve({ heart_rate_first_sports: ['swim', 'run'], version: 5 })
      }
      reads += 1
      return reads === 1
        ? Promise.resolve({ heart_rate_first_sports: ['swim'], version: 4 })
        : Promise.reject(new Error('boom'))
    })
    const { input } = await mountCard()

    await input('run').setValue(true)
    await flushPromises()
    expect(reads).toBe(2)
    await input('bike').setValue(true)
    await flushPromises()

    expect(writes().map((write) => write.headers)).toEqual([
      { 'If-Match': '"4"' },
      { 'If-Match': '"5"' },
    ])
    expect(writes()[1]!.body).toEqual({ heart_rate_first_sports: ['swim', 'run', 'bike'] })
  })

  it('disables every switch while a write is in flight', async () => {
    serve({ heart_rate_first_sports: [], version: 1 }, () => new Promise(() => {}))
    const { wrapper, input } = await mountCard()

    await input('run').setValue(true)
    await flushPromises()

    const switches = wrapper.findAll<HTMLInputElement>('input[role="switch"]')
    expect(switches).toHaveLength(OFFERED_SPORTS.length)
    expect(switches.every((element) => element.element.disabled)).toBe(true)
  })

  it('says the settings changed elsewhere, puts the switch back and reads them again', async () => {
    serve({ heart_rate_first_sports: [], version: 1 }, () =>
      Promise.reject(new HttpError(412, 'Precondition Failed')),
    )
    const { input } = await mountCard()

    await input('run').setValue(true)
    await flushPromises()

    expect(useToasts().toasts.value.map((toast) => toast.message)).toEqual([
      i18n.global.t('app.staleError'),
    ])
    expect(input('run').element.checked).toBe(false)
    expect(
      vi.mocked(apiFetch).mock.calls.filter(([, options]) => options?.method !== 'PUT'),
    ).toHaveLength(2)
  })

  it('says a write failed for any other reason', async () => {
    serve({ heart_rate_first_sports: [], version: 1 }, () => Promise.reject(new Error('boom')))
    const { input } = await mountCard()

    await input('run').setValue(true)
    await flushPromises()

    expect(useToasts().toasts.value.map((toast) => toast.message)).toEqual([
      i18n.global.t('training.load.settings.saveError'),
    ])
  })

  it.each([409, 503])('says a write failed, not that it was stale, on a %i', async (status) => {
    serve({ heart_rate_first_sports: [], version: 1 }, () =>
      Promise.reject(new HttpError(status, 'Refused')),
    )
    const { input } = await mountCard()

    await input('run').setValue(true)
    await flushPromises()

    expect(useToasts().toasts.value.map((toast) => toast.message)).toEqual([
      i18n.global.t('training.load.settings.saveError'),
    ])
  })

  it('offers a retry when the settings cannot be read', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))

    const { wrapper } = await mountCard()

    expect(wrapper.text()).toContain(i18n.global.t('training.load.settings.loadError'))
    expect(wrapper.find('button').text()).toBe(i18n.global.t('training.error.retry'))
  })

  it('reads the settings again when retry is pressed', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))
    const { wrapper } = await mountCard()

    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(vi.mocked(apiFetch).mock.calls.map(([path]) => path)).toEqual([
      '/training/load/settings',
      '/training/load/settings',
    ])
  })
})
