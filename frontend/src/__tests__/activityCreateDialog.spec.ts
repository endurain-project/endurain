import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

import { apiFetch, HttpError } from '@/services/http'
import { useToasts } from '@/composables/useToasts'
import i18n from '@/i18n'
import ActivityCreateDialog from '@/features/activities/components/ActivityCreateDialog.vue'
import { activityUuid } from './fixtures/activity'

vi.mock('@/services/http', async (importOriginal) => ({
  apiFetch: vi.fn<typeof apiFetch>(),
  HttpError: (await importOriginal<typeof import('@/services/http')>()).HttpError,
}))

const { units, profile, gearOptions } = await vi.hoisted(async () => {
  const { ref } = await import('vue')
  return {
    units: ref<'metric' | 'imperial'>('metric'),
    profile: ref<{ timezone: string | null }>({ timezone: 'Europe/Lisbon' }),
    gearOptions: ref({
      gearsByType: {} as Record<string, unknown[]>,
      isPending: false,
      isError: false,
      refetch: () => undefined,
    }),
  }
})
const profilePending = await vi.hoisted(async () => (await import('vue')).ref(false))

vi.mock('@/features/activities/composables/useActivityDetail', async (importOriginal) => {
  const { computed } = await import('vue')
  return {
    ...(await importOriginal<
      typeof import('@/features/activities/composables/useActivityDetail')
    >()),
    useDisplayUnits: () => computed(() => units.value),
    useActivityGearOptionsQuery: () => gearOptions,
  }
})

vi.mock('@/features/profile/composables/useProfile', () => ({
  useProfileQuery: () => ({ data: profile, isPending: profilePending }),
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

const SHOES = '00000000-0000-4000-8000-000000000010'

/** The activity the server answers a create with. */
const createdDto = {
  id: activityUuid(9),
  version: 1,
  user_id: activityUuid(1),
  name: 'Pool swim',
  activity_type: 'lap_swimming',
  distance: 1500,
  is_hidden: false,
  visibility: 'public',
  sources: [{ kind: 'manual', channel: 'manual', received_at: '2026-06-01T08:00:00Z' }],
}

let router: Router

async function openDialog(): Promise<VueWrapper> {
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div />' } },
      { path: '/activity/:id', name: 'activity', component: { template: '<div />' } },
    ],
  })
  await router.push('/')
  const wrapper = mount(ActivityCreateDialog, {
    props: { open: false },
    global: {
      plugins: [i18n, router, [VueQueryPlugin, { queryClient: new QueryClient() }]],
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
  await wrapper.setProps({ open: true })
  await flushPromises()
  return wrapper
}

const label = (key: string) => i18n.global.t(key)

/** Sets the value of the input with the given accessible name. */
async function fill(wrapper: VueWrapper, ariaLabel: string, value: string): Promise<void> {
  await wrapper.find(`input[aria-label="${ariaLabel}"]`).setValue(value)
}

/** Fills in the fields every entry needs. */
async function fillRequired(wrapper: VueWrapper): Promise<void> {
  await wrapper.find('input').setValue('Pool swim')
  await wrapper.find('select').setValue('lap_swimming')
  await fill(wrapper, label('activities.measured.startDate'), '2026-06-01')
  await fill(wrapper, label('activities.measured.startTime'), '07:30')
  await fill(wrapper, label('activities.measured.minutes'), '45')
}

/** The JSON body of the create request. */
function sentBody(): Record<string, unknown> {
  const call = vi.mocked(apiFetch).mock.calls.find(([path]) => path === '/activities')
  return JSON.parse((call as [string, { body: string }])[1].body) as Record<string, unknown>
}

const toastMessages = () => useToasts().toasts.value.map((toast) => toast.message)

beforeEach(() => {
  vi.clearAllMocks()
  units.value = 'metric'
  profile.value = { timezone: 'Europe/Lisbon' }
  profilePending.value = false
  gearOptions.value = {
    gearsByType: {},
    isPending: false,
    isError: false,
    refetch: () => undefined,
  }
  const { toasts, dismiss } = useToasts()
  toasts.value.forEach((toast) => dismiss(toast.id))
})

describe('ActivityCreateDialog loading', () => {
  it('shows a loading state, and no fields, until the profile that names the timezone is read', async () => {
    profilePending.value = true
    const wrapper = await openDialog()

    expect(wrapper.text()).toContain(label('activities.create.loading'))
    expect(wrapper.find('input').exists()).toBe(false)
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()

    profilePending.value = false
    await flushPromises()

    expect(wrapper.find('input').exists()).toBe(true)
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeUndefined()
  })
})

describe('ActivityCreateDialog fields', () => {
  it('offers every sport but multisport', async () => {
    const wrapper = await openDialog()
    const values = wrapper
      .find('select')
      .findAll('option')
      .map((option) => option.attributes('value'))

    expect(values).toContain('lap_swimming')
    expect(values).not.toContain('multisport')
  })

  it('names the timezone the start is read in, and starts now in it', async () => {
    profile.value = { timezone: 'Asia/Tokyo' }
    const wrapper = await openDialog()

    expect(wrapper.text()).toContain(
      label('activities.measured.timeZoneHint').replace('{timeZone}', 'Asia/Tokyo'),
    )
    const date = wrapper.find(`input[aria-label="${label('activities.measured.startDate')}"]`)
    expect((date.element as HTMLInputElement).value).toMatch(/^\d{4}-\d{2}-\d{2}$/)
  })

  it('labels the distance in the unit of the sport and the unit system', async () => {
    units.value = 'imperial'
    const wrapper = await openDialog()
    expect(wrapper.text()).toContain('Distance (mi)')

    await wrapper.find('select').setValue('lap_swimming')
    expect(wrapper.text()).toContain('Distance (yd)')
  })

  it('keeps the distance the same when a change of sport changes its unit', async () => {
    const wrapper = await openDialog()
    await wrapper.find('select').setValue('lap_swimming')
    const distance = wrapper.find('input[inputmode="decimal"]')
    await distance.setValue('1500')

    await wrapper.find('select').setValue('run')

    expect((distance.element as HTMLInputElement).value).toBe('1.5')
  })
})

describe('ActivityCreateDialog validation', () => {
  it('shows what is missing and sends no request', async () => {
    const wrapper = await openDialog()
    await fill(wrapper, label('activities.measured.startTime'), '')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(label('activities.edit.nameRequired'))
    expect(wrapper.text()).toContain(label('activities.measured.error.startRequired'))
    expect(wrapper.text()).toContain(label('activities.measured.error.durationRequired'))
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('refuses a perceived effort and a feeling out of range', async () => {
    const wrapper = await openDialog()
    await fillRequired(wrapper)
    const [rpe, feeling] = wrapper.findAll('input[type="number"][max="100"]')
    await rpe!.setValue('5')
    await feeling!.setValue('101')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('Enter a whole number from 10 to 100')
    expect(wrapper.text()).toContain('Enter a whole number from 0 to 100')
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('refuses a start the clocks skip', async () => {
    const wrapper = await openDialog()
    await fillRequired(wrapper)
    await fill(wrapper, label('activities.measured.startDate'), '2026-03-29')
    await fill(wrapper, label('activities.measured.startTime'), '01:30')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(label('activities.measured.error.startInvalid'))
    expect(apiFetch).not.toHaveBeenCalled()
  })
})

describe('ActivityCreateDialog submitting', () => {
  it('sends only what was entered, with the start in the profile timezone', async () => {
    vi.mocked(apiFetch).mockResolvedValue(createdDto)
    const wrapper = await openDialog()
    await fillRequired(wrapper)
    await wrapper.find('input[inputmode="decimal"]').setValue('1500')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledWith(
      '/activities',
      expect.objectContaining({ method: 'POST', idempotent: true }),
    )
    // No elevation, calories, ratings, notes, visibility or gear: the server applies its defaults.
    expect(sentBody()).toEqual({
      name: 'Pool swim',
      activity_type: 'lap_swimming',
      start_time: '2026-06-01T07:30:00+01:00',
      timezone: 'Europe/Lisbon',
      duration_seconds: 2700,
      distance: 1500,
    })
  })

  it('reads the start in a timezone that is not the browser one, and the numbers in the user units', async () => {
    vi.mocked(apiFetch).mockResolvedValue(createdDto)
    units.value = 'imperial'
    profile.value = { timezone: 'Asia/Tokyo' }
    const wrapper = await openDialog()
    await fillRequired(wrapper)
    await wrapper.find('select').setValue('run')
    await fill(wrapper, label('activities.measured.hours'), '1')
    await wrapper.find('input[inputmode="decimal"]').setValue('6.2')
    const [elevation] = wrapper.findAll('input[inputmode="decimal"]').slice(1)
    await elevation!.setValue('400')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentBody()).toMatchObject({
      start_time: '2026-06-01T07:30:00+09:00',
      timezone: 'Asia/Tokyo',
      duration_seconds: 6300,
      distance: 9978,
      elevation_gain: 122,
    })
  })

  it('falls back to the browser timezone when the profile has none', async () => {
    vi.mocked(apiFetch).mockResolvedValue(createdDto)
    profile.value = { timezone: null }
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentBody().timezone).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone)
  })

  it('sends the optional values that were entered', async () => {
    vi.mocked(apiFetch).mockResolvedValue(createdDto)
    const wrapper = await openDialog()
    await fillRequired(wrapper)
    const [rpe, feeling] = wrapper.findAll('input[type="number"][max="100"]')
    await rpe!.setValue('60')
    await feeling!.setValue('0')
    const [description, notes] = wrapper.findAll('textarea')
    await description!.setValue('Easy lengths')
    await notes!.setValue('Sore shoulder')
    await wrapper.findAll('select')[1]!.setValue('private')
    await wrapper
      .find('input[inputmode="numeric"][min="0"][step="1"]:not([aria-label])')
      .setValue('400')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentBody()).toMatchObject({
      workout_rpe: 60,
      workout_feeling: 0,
      description: 'Easy lengths',
      private_notes: 'Sore shoulder',
      visibility: 'private',
      calories: 400,
    })
  })

  it('submits once, and holds the submit button while the request is in flight', async () => {
    let resolve: (value: unknown) => void = () => undefined
    vi.mocked(apiFetch).mockReturnValue(new Promise((done) => (resolve = done)))
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledTimes(1)
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()

    resolve(createdDto)
    await flushPromises()
  })

  it('closes, says so and opens the new activity', async () => {
    vi.mocked(apiFetch).mockResolvedValue(createdDto)
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
    expect(toastMessages()).toEqual([label('activities.create.success')])
    expect(router.currentRoute.value.fullPath).toBe(`/activity/${activityUuid(9)}`)
  })
})

describe('ActivityCreateDialog gear', () => {
  beforeEach(() => {
    gearOptions.value = {
      gearsByType: { shoes: [{ id: SHOES, nickname: 'Road shoes' }] },
      isPending: false,
      isError: false,
      refetch: () => undefined,
    }
  })

  /** Opens the dialog on a run, which takes shoes, with the required fields filled in. */
  async function openRun(): Promise<VueWrapper> {
    vi.mocked(apiFetch).mockResolvedValue(createdDto)
    const wrapper = await openDialog()
    await wrapper.find('input').setValue('Morning run')
    await wrapper.find('select').setValue('run')
    await fill(wrapper, label('activities.measured.minutes'), '30')
    return wrapper
  }

  it('leaves the gear to the server by default', async () => {
    const wrapper = await openRun()
    expect(wrapper.text()).not.toContain('Road shoes')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentBody()).not.toHaveProperty('gear_ids')
  })

  it('sends the gear picked, or no gear at all', async () => {
    const wrapper = await openRun()
    await wrapper.find('input[role="switch"]').setValue(false)
    const picker = wrapper.findAll('select').slice(-1)[0]!
    expect(picker.findAll('option').map((option) => option.text())).toContain('Road shoes')

    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(sentBody().gear_ids).toEqual([])

    vi.mocked(apiFetch).mockClear()
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    await flushPromises()
    await wrapper.find('input').setValue('Morning run')
    await wrapper.find('select').setValue('run')
    await fill(wrapper, label('activities.measured.minutes'), '30')
    await wrapper.find('input[role="switch"]').setValue(false)
    await wrapper.findAll('select').slice(-1)[0]!.setValue(SHOES)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(sentBody().gear_ids).toEqual([SHOES])
  })

  it('offers no gear for a sport that takes none', async () => {
    const wrapper = await openDialog()
    await wrapper.find('select').setValue('yoga')

    expect(wrapper.find('input[role="switch"]').exists()).toBe(false)
  })
})

describe('ActivityCreateDialog refusals', () => {
  const sameEffort = () =>
    new HttpError(
      409,
      'Conflict',
      'Same effort',
      'urn:endurain:error:same-effort-exists',
      null,
      [],
      null,
      null,
      activityUuid(4),
    )

  it('links to the activity that is the same effort, and stays open', async () => {
    vi.mocked(apiFetch).mockRejectedValue(sameEffort())
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(label('activities.measured.sameEffort'))
    const link = wrapper.find(`a[href="/activity/${activityUuid(4)}"]`)
    expect(link.exists()).toBe(true)
    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(toastMessages()).toEqual([])
  })

  it('closes when the link to the existing activity is followed', async () => {
    vi.mocked(apiFetch).mockRejectedValue(sameEffort())
    const wrapper = await openDialog()
    await fillRequired(wrapper)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    await wrapper.find(`a[href="/activity/${activityUuid(4)}"]`).trigger('click')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
    expect(router.currentRoute.value.fullPath).toBe(`/activity/${activityUuid(4)}`)
  })

  it('does not take another 409 for a duplicate', async () => {
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(409, 'Conflict', 'Busy', 'urn:endurain:error:conflict'),
    )
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).not.toContain(label('activities.measured.sameEffort'))
    expect(toastMessages()).toEqual([label('activities.create.error')])
  })

  it('stays open and says the server refused a value', async () => {
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(422, 'Unprocessable', 'Invalid', 'urn:endurain:error:validation-failed'),
    )
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(toastMessages()).toEqual([label('activities.create.invalid')])
  })

  it('stays open and says the creation failed on any other error', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new HttpError(500, 'Server Error'))
    const wrapper = await openDialog()
    await fillRequired(wrapper)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(toastMessages()).toEqual([label('activities.create.error')])
  })
})
