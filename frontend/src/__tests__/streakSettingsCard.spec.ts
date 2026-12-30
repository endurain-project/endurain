import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import { apiFetch, HttpError } from '@/services/http'
import i18n from '@/i18n'
import { useToasts } from '@/composables/useToasts'
import { queryKeys } from '@/services/queryKeys'
import GoalsSettingsView from '@/features/goals/views/GoalsSettingsView.vue'
import { authedPinia } from './fixtures/authedPinia'

vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

interface StoredSettings {
  enabled: boolean
  target_unit: 'days' | 'activities'
  min_per_week: number
  activity_types: string[]
  version: number
}

const SETTINGS_PATH = '/profile/streak-settings'

/** Serves the settings, which the test may change, and answers a write with `write`. */
function serve(
  stored: StoredSettings,
  write: (body: Omit<StoredSettings, 'version'>) => Promise<unknown> = (body) =>
    Promise.resolve({ ...body, version: stored.version + 1 }),
) {
  vi.mocked(apiFetch).mockImplementation((path: string, options?: RequestInit) => {
    if (path !== SETTINGS_PATH) {
      return Promise.resolve({ items: [], total: 0 })
    }
    return options?.method === 'PUT'
      ? write(JSON.parse(options.body as string) as Omit<StoredSettings, 'version'>)
      : Promise.resolve({ ...stored })
  })
}

/** The writes sent, with their parsed body. */
function writes() {
  return vi
    .mocked(apiFetch)
    .mock.calls.filter(([path, options]) => path === SETTINGS_PATH && options?.method === 'PUT')
    .map(([, options]) => ({
      headers: options?.headers,
      body: JSON.parse(options?.body as string) as unknown,
    }))
}

async function mountSettings() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = mount(GoalsSettingsView, {
    global: {
      plugins: [i18n, authedPinia(), [VueQueryPlugin, { queryClient }]],
      stubs: { GoalFormDialog: true, ConfirmDialog: true, Popover: true },
    },
  })
  await flushPromises()
  const form = () => wrapper.find('[data-testid="streak-settings"]')
  const toggle = (label: string) => {
    const found = form()
      .findAll('label')
      .find((element) => element.text() === label && element.find('input').exists())
    if (!found) {
      throw new Error(`No switch "${label}"`)
    }
    return found.find<HTMLInputElement>('input')
  }
  const unit = () => form().find<HTMLSelectElement>('select')
  const target = () => form().find<HTMLInputElement>('input[type="number"]')
  const save = async () => {
    await form().trigger('submit')
    await flushPromises()
  }
  return { wrapper, queryClient, form, toggle, unit, target, save }
}

const messages = () => useToasts().toasts.value.map((toast) => toast.message)

describe('streak settings', () => {
  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
    const { toasts, dismiss } = useToasts()
    toasts.value.forEach((toast) => dismiss(toast.id))
  })

  it('titles the activity types like the field labels', async () => {
    serve({
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: ['run'],
      version: 1,
    })
    const { form } = await mountSettings()

    expect(form().get('legend').classes()).toEqual(
      expect.arrayContaining(form().get('[data-slot="label"]').classes()),
    )
  })

  it('shows the stored target and types', async () => {
    serve({
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: ['run'],
      version: 1,
    })

    const { target, toggle } = await mountSettings()

    expect(target().element.value).toBe('3')
    expect(toggle('Count every activity type').element.checked).toBe(false)
    expect(toggle('Run').element.checked).toBe(true)
    expect(toggle('Yoga').element.checked).toBe(false)
  })

  it('offers only the switch while the streak is off, and the stored target once it is on', async () => {
    serve({ enabled: false, target_unit: 'days', min_per_week: 4, activity_types: [], version: 1 })
    const { toggle, unit, target, save } = await mountSettings()

    expect(toggle('Track my weekly streak').element.checked).toBe(false)
    expect(unit().exists()).toBe(false)
    expect(target().exists()).toBe(false)

    await toggle('Track my weekly streak').setValue(true)
    expect(target().element.value).toBe('4')
    await save()

    expect(writes()[0]!.body).toEqual({
      enabled: true,
      target_unit: 'days',
      min_per_week: 4,
      activity_types: [],
    })
  })

  it('turns the streak off and keeps the stored target and types, whatever was entered', async () => {
    serve({
      enabled: true,
      target_unit: 'activities',
      min_per_week: 9,
      activity_types: ['run'],
      version: 1,
    })
    const { toggle, target, save } = await mountSettings()

    await target().setValue(99)
    await toggle('Track my weekly streak').setValue(false)
    await save()

    expect(writes()[0]!.body).toEqual({
      enabled: false,
      target_unit: 'activities',
      min_per_week: 9,
      activity_types: ['run'],
    })
  })

  it('offers no types while every type counts', async () => {
    serve({ enabled: true, target_unit: 'days', min_per_week: 1, activity_types: [], version: 1 })

    const { form, toggle } = await mountSettings()

    expect(toggle('Count every activity type').element.checked).toBe(true)
    expect(form().find('fieldset').exists()).toBe(false)
  })

  it('saves the target and the types under the version read, and refreshes the streaks', async () => {
    serve({
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: ['run'],
      version: 4,
    })
    const { queryClient, target, toggle, save } = await mountSettings()
    const invalidateQueries = vi.spyOn(queryClient, 'invalidateQueries')

    await target().setValue(5)
    await toggle('Yoga').setValue(true)
    await save()

    expect(writes()).toEqual([
      {
        headers: { 'If-Match': '"4"' },
        body: {
          enabled: true,
          target_unit: 'days',
          min_per_week: 5,
          activity_types: ['run', 'yoga'],
        },
      },
    ])
    expect(messages()).toEqual(['Streak settings saved'])
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: queryKeys.activities.streak() })
    expect(invalidateQueries).toHaveBeenCalledWith({
      queryKey: queryKeys.activities.profileOverviews(),
    })
  })

  it('sends no type when every type counts', async () => {
    serve({
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: ['run'],
      version: 1,
    })
    const { toggle, save } = await mountSettings()

    await toggle('Count every activity type').setValue(true)
    await save()

    expect(writes()[0]!.body).toEqual({
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: [],
    })
  })

  it('asks for a type when not every type counts and none is chosen', async () => {
    serve({ enabled: true, target_unit: 'days', min_per_week: 3, activity_types: [], version: 1 })
    const { form, toggle, save } = await mountSettings()

    await toggle('Count every activity type').setValue(false)
    await save()

    expect(form().find('[role="alert"]').text()).toBe(
      'Select at least one activity type, or count every type.',
    )
    expect(writes()).toEqual([])

    await toggle('Run').setValue(true)
    expect(form().find('[role="alert"]').exists()).toBe(false)
  })

  it.each(['0', '8', '2.5', ''])('refuses a target of "%s"', async (value) => {
    serve({ enabled: true, target_unit: 'days', min_per_week: 3, activity_types: [], version: 1 })
    const { form, target, save } = await mountSettings()

    await target().setValue(value)
    await save()

    expect(form().find('[role="alert"]').text()).toBe('Enter a whole number between 1 and 7.')
    expect(writes()).toEqual([])
  })

  it('saves a target in activities, which may be higher than the days of a week', async () => {
    serve({ enabled: true, target_unit: 'days', min_per_week: 3, activity_types: [], version: 1 })
    const { form, unit, target, save } = await mountSettings()
    expect(unit().element.value).toBe('days')
    expect(form().text()).toContain('Active days per week')

    await unit().setValue('activities')
    await target().setValue(21)
    expect(form().text()).toContain('Activities per week')
    await save()

    expect(writes()[0]!.body).toEqual({
      enabled: true,
      target_unit: 'activities',
      min_per_week: 21,
      activity_types: [],
    })
  })

  it('refuses more activities than allowed, and a number of activities that no week has in days', async () => {
    serve({
      enabled: true,
      target_unit: 'activities',
      min_per_week: 10,
      activity_types: [],
      version: 1,
    })
    const { form, unit, target, save } = await mountSettings()

    await target().setValue(22)
    await save()
    expect(form().find('[role="alert"]').text()).toBe('Enter a whole number between 1 and 21.')

    await target().setValue(10)
    await unit().setValue('days')
    await save()
    expect(form().find('[role="alert"]').text()).toBe('Enter a whole number between 1 and 7.')
    expect(writes()).toEqual([])
  })

  it('shows what was saved elsewhere after a stale write', async () => {
    const stored: StoredSettings = {
      enabled: true,
      target_unit: 'days',
      min_per_week: 3,
      activity_types: [],
      version: 1,
    }
    serve(stored, () => Promise.reject(new HttpError(412, 'Precondition Failed')))
    const { target, save } = await mountSettings()
    Object.assign(stored, { min_per_week: 6, version: 2 })

    await target().setValue(4)
    await save()

    expect(messages()).toEqual([i18n.global.t('app.staleError')])
    expect(target().element.value).toBe('6')
  })

  it('keeps what was entered when a save fails for another reason', async () => {
    serve(
      { enabled: true, target_unit: 'days', min_per_week: 3, activity_types: [], version: 1 },
      () => Promise.reject(new HttpError(503, 'Unavailable')),
    )
    const { target, save } = await mountSettings()

    await target().setValue(4)
    await save()

    expect(messages()).toEqual([i18n.global.t('settings.goals.streak.saveError')])
    expect(target().element.value).toBe('4')
  })

  it('offers a retry when the settings cannot be read', async () => {
    vi.mocked(apiFetch).mockImplementation((path: string) =>
      path === SETTINGS_PATH
        ? Promise.reject(new Error('boom'))
        : Promise.resolve({ items: [], total: 0 }),
    )
    const { wrapper } = await mountSettings()

    const alert = wrapper
      .findAll('[role="alert"]')
      .find((element) => element.text().includes("Couldn't load the streak settings"))
    await alert!.find('button').trigger('click')
    await flushPromises()

    expect(vi.mocked(apiFetch).mock.calls.filter(([path]) => path === SETTINGS_PATH)).toHaveLength(
      2,
    )
  })
})
