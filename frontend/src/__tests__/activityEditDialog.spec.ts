import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { createMemoryHistory, createRouter } from 'vue-router'

import { apiFetch, HttpError } from '@/services/http'
import { useToasts } from '@/composables/useToasts'
import i18n from '@/i18n'
import { queryKeys } from '@/services/queryKeys'
import ActivityEditDialog from '@/features/activities/components/ActivityEditDialog.vue'
import { makeActivity, makeActivitySummary, activityUuid, userUuid } from './fixtures/activity'
import type { Activity, ActivitySummary } from '@/features/activities/types'

vi.mock('@/services/http', async (importOriginal) => ({
  apiFetch: vi.fn<typeof apiFetch>(),
  HttpError: (await importOriginal<typeof import('@/services/http')>()).HttpError,
}))

const { units } = await vi.hoisted(async () => ({
  units: (await import('vue')).ref<'metric' | 'imperial'>('metric'),
}))

vi.mock('@/features/activities/composables/useActivityDetail', async (importOriginal) => {
  const { computed } = await import('vue')
  return {
    ...(await importOriginal<
      typeof import('@/features/activities/composables/useActivityDetail')
    >()),
    useDisplayUnits: () => computed(() => units.value),
  }
})

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/', name: 'home', component: { template: '<div />' } },
    { path: '/activity/:id', name: 'activity', component: { template: '<div />' } },
  ],
})

async function openDialog(
  activity: Activity | ActivitySummary = makeActivity(),
  queryClient = new QueryClient(),
) {
  const wrapper = mount(ActivityEditDialog, {
    props: { open: false, activity },
    global: {
      plugins: [i18n, router, [VueQueryPlugin, { queryClient }]],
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
  return wrapper
}

/** The switch that leaves the activity out of the detected thresholds, or `undefined` when not shown. */
function thresholdSwitch(wrapper: Awaited<ReturnType<typeof openDialog>>) {
  return wrapper
    .findAll('label')
    .find((element) => element.text() === i18n.global.t('activities.edit.excludedFromThresholds'))
    ?.get('input[role="switch"]')
}

describe('ActivityEditDialog name', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows a required-name error for a blank name and sends no request', async () => {
    const wrapper = await openDialog()
    const name = wrapper.find('input')

    await name.setValue('   ')
    await name.trigger('blur')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.nameRequired'))
    expect(apiFetch).not.toHaveBeenCalled()
  })
})

describe('ActivityEditDialog type', () => {
  it('does not offer the multisport type, which only the server sets', async () => {
    const wrapper = await openDialog()
    const values = wrapper.findAll('option').map((option) => option.attributes('value'))

    expect(values).toContain('run')
    expect(values).not.toContain('multisport')
  })
})

describe('ActivityEditDialog threshold use', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(apiFetch).mockResolvedValue({
      id: activityUuid(1),
      version: 2,
      name: 'Morning run',
      activity_type: 'run',
      distance: 1,
      is_hidden: false,
      visibility: 'public',
    })
  })

  it.each([true, false])('shows whether the activity is left out: %s', async (excluded) => {
    const wrapper = await openDialog(makeActivity({ excludedFromThresholds: excluded }))

    expect((thresholdSwitch(wrapper)!.element as HTMLInputElement).checked).toBe(excluded)
    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.excludedFromThresholdsHint'))
  })

  it('sends the switch', async () => {
    const wrapper = await openDialog()

    await thresholdSwitch(wrapper)!.setValue(true)
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = JSON.parse(vi.mocked(apiFetch).mock.calls[0]![1]!.body as string)
    expect(body).toMatchObject({ excluded_from_thresholds: true })
  })
})

describe('ActivityEditDialog privacy', () => {
  it('titles the hide switches like the field labels', async () => {
    const wrapper = await openDialog()
    const legend = wrapper
      .findAll('legend')
      .find((element) => element.text() === i18n.global.t('activities.edit.privacyTitle'))

    expect(legend?.classes()).toEqual(
      expect.arrayContaining(wrapper.get('[data-slot="label"]').classes()),
    )
  })
})

describe('ActivityEditDialog from a list row', () => {
  /** The full read of the activity: it carries the private notes and a newer version. */
  const fullDto = {
    id: activityUuid(1),
    user_id: userUuid(7),
    version: 6,
    name: 'Morning run',
    activity_type: 'run',
    distance: 10000,
    is_hidden: false,
    visibility: 'public',
    private_notes: 'Left knee felt tight',
  }

  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows a loading state, reads the full activity, then fills the form from it', async () => {
    let resolve: (value: unknown) => void = () => undefined
    vi.mocked(apiFetch).mockReturnValue(new Promise((done) => (resolve = done)))

    const wrapper = await openDialog(makeActivitySummary({ id: activityUuid(1) }))

    expect(apiFetch).toHaveBeenCalledWith(`/activities/${activityUuid(1)}`)
    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.loading'))
    expect(wrapper.find('input').exists()).toBe(false)
    expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()

    resolve(fullDto)
    await flushPromises()

    expect(wrapper.text()).not.toContain(i18n.global.t('activities.edit.loading'))
    const notes = wrapper
      .findAll('textarea')
      .map((area) => (area.element as HTMLTextAreaElement).value)
    expect(notes).toContain('Left knee felt tight')
  })

  it('saves with the version of the full activity as If-Match', async () => {
    vi.mocked(apiFetch).mockResolvedValue(fullDto)
    const wrapper = await openDialog(makeActivitySummary({ id: activityUuid(1), version: 2 }))
    await flushPromises()

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledWith(
      `/activities/${activityUuid(1)}`,
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"6"' } }),
    )
  })

  it('offers a retry when the activity cannot be read', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new Error('boom'))
    const wrapper = await openDialog(makeActivitySummary({ id: activityUuid(1) }))
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.loadError'))
    expect(wrapper.find('input').exists()).toBe(false)
  })

  it('reads nothing when it is given the full activity', async () => {
    const wrapper = await openDialog(makeActivity({ privateNotes: 'Already here' }))
    await flushPromises()

    expect(apiFetch).not.toHaveBeenCalled()
    const notes = wrapper
      .findAll('textarea')
      .map((area) => (area.element as HTMLTextAreaElement).value)
    expect(notes).toContain('Already here')
  })
})

describe('ActivityEditDialog saving', () => {
  const toastMessages = () => useToasts().toasts.value.map((toast) => toast.message)

  beforeEach(() => {
    vi.clearAllMocks()
    const { toasts, dismiss } = useToasts()
    toasts.value.forEach((toast) => dismiss(toast.id))
  })

  it('sends the version the form was filled from, not a newer one that arrived while it was open', async () => {
    const wrapper = await openDialog(makeActivity({ version: 3 }))
    await wrapper.setProps({ activity: makeActivity({ version: 4, name: 'Renamed elsewhere' }) })

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledWith(
      `/activities/${activityUuid(1)}`,
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"3"' } }),
    )
  })

  it('closes and says the activity changed when the save is refused as stale', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new HttpError(412, 'Precondition Failed'))
    const wrapper = await openDialog()

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
    expect(toastMessages()).toEqual([i18n.global.t('activities.edit.staleError')])
  })

  it('stays open and says the save failed on any other error', async () => {
    vi.mocked(apiFetch).mockRejectedValue(new HttpError(500, 'Server Error'))
    const wrapper = await openDialog()

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(toastMessages()).toEqual([i18n.global.t('activities.edit.error')])
  })
})

describe('ActivityEditDialog on a multisport activity', () => {
  const parent = makeActivity({ activityType: 'multisport', name: 'Sunday triathlon' })

  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(apiFetch).mockResolvedValue({
      id: parent.id,
      version: 2,
      name: 'Sunday triathlon',
      activity_type: 'multisport',
      distance: 1,
      is_hidden: false,
      visibility: 'public',
    })
  })

  it('shows the multisport type in a disabled select', async () => {
    const wrapper = await openDialog(parent)
    const type = wrapper.findAll('select')[0]!

    expect(type.attributes('disabled')).toBeDefined()
    expect(type.findAll('option').map((option) => option.attributes('value'))).toEqual([
      'multisport',
    ])
    expect(type.text()).toContain(i18n.global.t('activities.types.multisport'))
  })

  it('keeps the privacy editable and says it applies to every leg', async () => {
    const wrapper = await openDialog(parent)

    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.multisportPrivacyNote'))
    expect(wrapper.findAll('select')[1]!.attributes('disabled')).toBeUndefined()
    const switches = wrapper.findAll('input[role="switch"]')
    expect(switches.length).toBeGreaterThan(0)
    expect(switches.every((toggle) => toggle.attributes('disabled') === undefined)).toBe(true)
  })

  it('does not show the threshold switch, which each leg has', async () => {
    const wrapper = await openDialog(parent)

    expect(thresholdSwitch(wrapper)).toBeUndefined()
  })

  it('sends the privacy fields but not the type or the threshold switch', async () => {
    const wrapper = await openDialog(parent)

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = JSON.parse(vi.mocked(apiFetch).mock.calls[0]![1]!.body as string)
    expect(body).not.toHaveProperty('activity_type')
    expect(body).not.toHaveProperty('excluded_from_thresholds')
    expect(body).toMatchObject({ visibility: 'public', hide_map: false, is_hidden: false })
  })
})

describe('ActivityEditDialog on a leg', () => {
  const leg = makeActivity({ parentActivityId: activityUuid(9), activityType: 'run' })

  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(apiFetch).mockResolvedValue({
      id: leg.id,
      version: 2,
      name: 'Morning run',
      activity_type: 'run',
      distance: 1,
      is_hidden: false,
      visibility: 'public',
    })
  })

  it('disables the privacy controls with a note that privacy is set on the multisport activity', async () => {
    const wrapper = await openDialog(leg)

    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.legPrivacyNote'))
    const visibility = wrapper
      .findAll('label')
      .find((element) => element.text() === i18n.global.t('activities.edit.visibility'))
    expect(
      wrapper.find(`select#${CSS.escape(visibility!.attributes('for')!)}`).attributes('disabled'),
    ).toBeDefined()
    const switches = wrapper
      .findAll('input[role="switch"]')
      .filter((toggle) => toggle.element !== thresholdSwitch(wrapper)!.element)
    expect(switches.length).toBeGreaterThan(0)
    expect(switches.every((toggle) => toggle.attributes('disabled') !== undefined)).toBe(true)
  })

  it('keeps the name, description, notes, type and threshold switch editable', async () => {
    const wrapper = await openDialog(leg)

    expect(thresholdSwitch(wrapper)!.attributes('disabled')).toBeUndefined()
    expect(wrapper.find('input').attributes('disabled')).toBeUndefined()
    expect(wrapper.findAll('select')[0]!.attributes('disabled')).toBeUndefined()
    expect(
      wrapper.findAll('textarea').every((area) => area.attributes('disabled') === undefined),
    ).toBe(true)
  })

  it('sends the editable fields and none of the privacy fields', async () => {
    const wrapper = await openDialog(leg)
    await wrapper.find('input').setValue('Easy run')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = JSON.parse(vi.mocked(apiFetch).mock.calls[0]![1]!.body as string)
    expect(Object.keys(body).sort()).toEqual(
      ['activity_type', 'description', 'excluded_from_thresholds', 'name', 'private_notes'].sort(),
    )
    expect(body).toMatchObject({ name: 'Easy run', activity_type: 'run' })
  })

  it('does not offer the multisport type for an ordinary activity either', async () => {
    const wrapper = await openDialog(leg)
    const values = wrapper.findAll('select')[0]!.findAll('option')

    expect(values.map((option) => option.attributes('value'))).not.toContain('multisport')
  })
})

/** A manual entry: Lisbon, 07:30 local on 2026-06-01, 10 km in 1 h 15 min 30 s, with elevation and calories. */
function makeManualEntry(overrides: Partial<Activity> = {}): Activity {
  return makeActivity({
    version: 4,
    sourceKinds: ['manual'],
    startTime: '2026-06-01T06:30:00Z',
    timezone: 'Europe/Lisbon',
    distance: 10000,
    totalElapsedTime: 4530,
    totalTimerTime: 4530,
    elevationGain: 120,
    calories: 600,
    ...overrides,
  })
}

/** The JSON body of the PATCH the dialog sent. */
function patchBody(): Record<string, unknown> {
  const call = vi.mocked(apiFetch).mock.calls.find(([, init]) => init?.method === 'PATCH')
  return JSON.parse((call as [string, { body: string }])[1].body) as Record<string, unknown>
}

const MEASURED_MEMBERS = [
  'distance',
  'start_time',
  'duration_seconds',
  'elevation_gain',
  'calories',
]

describe('ActivityEditDialog measured fields', () => {
  const toastMessages = () => useToasts().toasts.value.map((toast) => toast.message)
  const startDate = () => i18n.global.t('activities.measured.startDate')
  const startTime = () => i18n.global.t('activities.measured.startTime')
  const minutes = () => i18n.global.t('activities.measured.minutes')

  beforeEach(() => {
    vi.clearAllMocks()
    units.value = 'metric'
    vi.mocked(apiFetch).mockResolvedValue({})
    const { toasts, dismiss } = useToasts()
    toasts.value.forEach((toast) => dismiss(toast.id))
  })

  it.each([
    ['a recorded file', ['file']],
    ['a manual entry and a file', ['manual', 'file']],
    ['a Strava activity', ['strava']],
    ['no known source', []],
  ] as const)('shows no measured fields for %s', async (_name, sourceKinds) => {
    const wrapper = await openDialog(makeManualEntry({ sourceKinds: [...sourceKinds] }))

    expect(wrapper.find('input[type="date"]').exists()).toBe(false)
    expect(wrapper.find('input[type="time"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain(i18n.global.t('activities.edit.measuredHint'))
  })

  it('shows the measured fields of a manual entry, in the timezone it was recorded in', async () => {
    const wrapper = await openDialog(makeManualEntry())

    const value = (label: string) =>
      (wrapper.find(`input[aria-label="${label}"]`).element as HTMLInputElement).value
    expect(value(startDate())).toBe('2026-06-01')
    expect(value(startTime())).toBe('07:30')
    expect(value(i18n.global.t('activities.measured.hours'))).toBe('1')
    expect(value(minutes())).toBe('15')
    expect(value(i18n.global.t('activities.measured.seconds'))).toBe('30')
    expect(wrapper.text()).toContain(i18n.global.t('activities.edit.measuredHint'))
    expect(wrapper.text()).toContain('Distance (km)')
  })

  it('shows the distance and elevation in the user units', async () => {
    units.value = 'imperial'
    const wrapper = await openDialog(makeManualEntry())

    const [distance, elevation] = wrapper
      .findAll('input[inputmode="decimal"]')
      .map((input) => (input.element as HTMLInputElement).value)
    expect(distance).toBe('6.21')
    expect(elevation).toBe('393.7')
    expect(wrapper.text()).toContain('Distance (mi)')
    expect(wrapper.text()).toContain('Elevation gain (ft)')
  })

  it('sends none of the measured fields when none changed, so rounded text never overwrites them', async () => {
    units.value = 'imperial'
    const wrapper = await openDialog(makeManualEntry())

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = patchBody()
    for (const member of MEASURED_MEMBERS) {
      expect(body).not.toHaveProperty(member)
    }
  })

  it('sends only the measured fields that changed, with the version it read as If-Match', async () => {
    const wrapper = await openDialog(makeManualEntry())
    await wrapper.find('input[inputmode="decimal"]').setValue('12.5')
    await wrapper.find(`input[aria-label="${startTime()}"]`).setValue('08:00')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(apiFetch).toHaveBeenCalledWith(
      `/activities/${activityUuid(1)}`,
      expect.objectContaining({ method: 'PATCH', headers: { 'If-Match': '"4"' } }),
    )
    const body = patchBody()
    expect(body).toMatchObject({ distance: 12500, start_time: '2026-06-01T08:00:00+01:00' })
    for (const member of ['duration_seconds', 'elevation_gain', 'calories']) {
      expect(body).not.toHaveProperty(member)
    }
  })

  describe('on a change of sport', () => {
    const distanceInput = (wrapper: Awaited<ReturnType<typeof openDialog>>) =>
      wrapper.find('input[inputmode="decimal"]')
    const distanceValue = (wrapper: Awaited<ReturnType<typeof openDialog>>) =>
      (distanceInput(wrapper).element as HTMLInputElement).value

    it('shows the seeded distance again after a cancelled sport change and sends none', async () => {
      const wrapper = await openDialog(makeManualEntry({ activityType: 'run' }))
      await wrapper.find('select').setValue('lap_swimming')
      expect(distanceValue(wrapper)).toBe('10000')

      await wrapper.setProps({ open: false })
      await wrapper.setProps({ open: true })
      await flushPromises()
      expect(distanceValue(wrapper)).toBe('10')

      await wrapper.find('form').trigger('submit')
      await flushPromises()
      expect(patchBody()).not.toHaveProperty('distance')
    })

    it('sends no distance after an untouched distance changes unit, and shows the stored metres back', async () => {
      const wrapper = await openDialog(
        makeManualEntry({ activityType: 'lap_swimming', distance: 1234 }),
      )
      await wrapper.find('select').setValue('run')
      expect(distanceValue(wrapper)).toBe('1.23')

      await wrapper.find('form').trigger('submit')
      await flushPromises()
      expect(patchBody()).not.toHaveProperty('distance')
      expect(patchBody().activity_type).toBe('run')

      await wrapper.find('select').setValue('lap_swimming')
      expect(distanceValue(wrapper)).toBe('1234')
    })

    it('sends the typed distance converted to the new unit', async () => {
      const wrapper = await openDialog(makeManualEntry({ activityType: 'run' }))
      await distanceInput(wrapper).setValue('1.5')
      await wrapper.find('select').setValue('lap_swimming')
      expect(distanceValue(wrapper)).toBe('1500')

      await wrapper.find('form').trigger('submit')
      await flushPromises()
      expect(patchBody().distance).toBe(1500)
    })
  })

  it('keeps the stored seconds of the start when only the date changes', async () => {
    const wrapper = await openDialog(makeManualEntry({ startTime: '2026-06-01T06:30:45Z' }))
    await wrapper.find(`input[aria-label="${startDate()}"]`).setValue('2026-06-02')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(patchBody().start_time).toBe('2026-06-02T07:30:45+01:00')
  })

  it('reads a changed start in the activity timezone, not the browser one', async () => {
    const wrapper = await openDialog(makeManualEntry({ timezone: 'Asia/Tokyo' }))
    await wrapper.find(`input[aria-label="${startDate()}"]`).setValue('2026-06-02')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(patchBody().start_time).toBe('2026-06-02T15:30:00+09:00')
  })

  it('sends a changed duration in seconds', async () => {
    const wrapper = await openDialog(makeManualEntry())
    await wrapper.find(`input[aria-label="${minutes()}"]`).setValue('30')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(patchBody().duration_seconds).toBe(5430)
  })

  it('refuses a duration of zero without sending a request', async () => {
    const wrapper = await openDialog(makeManualEntry())
    for (const key of ['hours', 'minutes', 'seconds']) {
      await wrapper
        .find(`input[aria-label="${i18n.global.t(`activities.measured.${key}`)}"]`)
        .setValue('0')
    }

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.measured.error.durationRequired'))
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('refuses to clear the elevation, which the server cannot remove', async () => {
    const wrapper = await openDialog(makeManualEntry())
    await wrapper.findAll('input[inputmode="decimal"]')[1]!.setValue('')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.measured.error.cannotClear'))
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it('closes, says a recording measured the activity, and refetches it', async () => {
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(409, 'Conflict', 'Recorded', 'urn:endurain:error:measured-by-recording'),
    )
    const queryClient = new QueryClient()
    const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
    const wrapper = await openDialog(makeManualEntry(), queryClient)
    await wrapper.find('input[inputmode="decimal"]').setValue('12')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.emitted('update:open')).toEqual([[false]])
    expect(toastMessages()).toEqual([i18n.global.t('activities.edit.measuredByRecording')])
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: queryKeys.activities.detail(activityUuid(1)),
      exact: true,
    })
  })

  it('links to the activity the new time collides with, and stays open', async () => {
    vi.mocked(apiFetch).mockRejectedValue(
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
      ),
    )
    const wrapper = await openDialog(makeManualEntry())
    await wrapper.find(`input[aria-label="${startTime()}"]`).setValue('08:00')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.measured.sameEffort'))
    expect(wrapper.find(`a[href="/activity/${activityUuid(4)}"]`).exists()).toBe(true)
    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(toastMessages()).toEqual([])
  })

  it('does not take another 409 for either refusal', async () => {
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(409, 'Conflict', 'Busy', 'urn:endurain:error:conflict'),
    )
    const wrapper = await openDialog(makeManualEntry())

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).not.toContain(i18n.global.t('activities.measured.sameEffort'))
    expect(wrapper.emitted('update:open')).toBeUndefined()
    expect(toastMessages()).toEqual([i18n.global.t('activities.edit.error')])
  })
})

describe('ActivityEditDialog ratings', () => {
  /** The select of a rating, found by its label. */
  function ratingSelect(wrapper: Awaited<ReturnType<typeof openDialog>>, key: string) {
    const text = i18n.global.t(key)
    const field = wrapper.findAll('label').find((element) => element.text() === text)
    return wrapper.find(`select#${CSS.escape(field!.attributes('for')!)}`)
  }
  const rpeSelect = (wrapper: Awaited<ReturnType<typeof openDialog>>) =>
    ratingSelect(wrapper, 'activities.ratings.rpe')
  const feelingSelect = (wrapper: Awaited<ReturnType<typeof openDialog>>) =>
    ratingSelect(wrapper, 'activities.ratings.feeling')
  const selectedText = (select: ReturnType<typeof rpeSelect>) =>
    (select.element as HTMLSelectElement).selectedOptions[0]!.textContent!.trim()

  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(apiFetch).mockResolvedValue({})
  })

  it('offers Not set first, then the levels, with the number next to the effort word', async () => {
    const wrapper = await openDialog(makeActivity())

    const rpe = rpeSelect(wrapper).findAll('option')
    expect(rpe).toHaveLength(11)
    expect(rpe[0]!.text()).toBe(i18n.global.t('activities.ratings.notSet'))
    expect(rpe[7]!.text()).toBe('7 · Very hard')
    expect(rpe[10]!.text()).toBe('10 · Maximal')
    const feeling = feelingSelect(wrapper).findAll('option')
    expect(feeling.map((option) => option.text())).toEqual([
      i18n.global.t('activities.ratings.notSet'),
      'Very weak',
      'Weak',
      'Normal',
      'Strong',
      'Very strong',
    ])
  })

  it('seeds both selects from the activity, for any activity', async () => {
    const wrapper = await openDialog(
      makeActivity({ sourceKinds: ['file'], workoutRpe: 60, workoutFeeling: 0 }),
    )

    expect(selectedText(rpeSelect(wrapper))).toBe('6 · Hard')
    expect(selectedText(feelingSelect(wrapper))).toBe('Very weak')
  })

  it('seeds them from the full read when given a list row', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({
      id: activityUuid(1),
      user_id: userUuid(7),
      version: 6,
      name: 'Morning run',
      activity_type: 'run',
      distance: 10000,
      is_hidden: false,
      visibility: 'public',
      workout_rpe: 100,
      workout_feeling: 75,
    })
    const wrapper = await openDialog(makeActivitySummary({ id: activityUuid(1) }))
    await flushPromises()

    expect(selectedText(rpeSelect(wrapper))).toBe('10 · Maximal')
    expect(selectedText(feelingSelect(wrapper))).toBe('Strong')
  })

  it('sends neither when neither changed', async () => {
    const wrapper = await openDialog(makeActivity({ workoutRpe: 60, workoutFeeling: null }))

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = patchBody()
    expect(body).not.toHaveProperty('workout_rpe')
    expect(body).not.toHaveProperty('workout_feeling')
  })

  it('leaves an off-grid stored value out of the body, though it is shown as the nearest level', async () => {
    const wrapper = await openDialog(makeActivity({ workoutRpe: 35, workoutFeeling: 60 }))

    expect(selectedText(rpeSelect(wrapper))).toBe('4 · Somewhat hard')
    expect(selectedText(feelingSelect(wrapper))).toBe('Normal')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = patchBody()
    expect(body).not.toHaveProperty('workout_rpe')
    expect(body).not.toHaveProperty('workout_feeling')
  })

  it('sends the stored value of the level picked, and only for the one that changed', async () => {
    const wrapper = await openDialog(makeActivity({ workoutRpe: 60, workoutFeeling: 25 }))
    await rpeSelect(wrapper).setValue('80')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = patchBody()
    expect(body).toMatchObject({ workout_rpe: 80 })
    expect(body).not.toHaveProperty('workout_feeling')
  })

  it('sends a rating the athlete set on an unrated activity', async () => {
    const wrapper = await openDialog(makeActivity())
    await feelingSelect(wrapper).setValue('0')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(patchBody()).toMatchObject({ workout_feeling: 0 })
  })

  it('sends null for a rating changed to Not set', async () => {
    const wrapper = await openDialog(makeActivity({ workoutRpe: 60, workoutFeeling: 25 }))
    await rpeSelect(wrapper).findAll('option')[0]!.setValue()

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const body = patchBody()
    expect(body).toMatchObject({ workout_rpe: null })
    expect(body).not.toHaveProperty('workout_feeling')
  })

  it('sends an off-grid value as the level when the athlete picks the level it showed as', async () => {
    const wrapper = await openDialog(makeActivity({ workoutRpe: 35 }))
    await rpeSelect(wrapper).setValue('20')
    await rpeSelect(wrapper).setValue('40')

    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(patchBody()).not.toHaveProperty('workout_rpe')
  })
})
