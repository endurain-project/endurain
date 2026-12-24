import { ref } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { Activity } from '@/features/activities/types'
import type { DefaultGear } from '@/features/profile/types'
import type { Gear, GearType } from '@/features/gears/types'
import type { setActivityGear } from '@/features/activities/services/activities'
import type { updateDefaultGear } from '@/features/profile/services/defaultGear'

import ActivityGearCard from '@/features/activities/components/ActivityGearCard.vue'
import ActivityGearLink from '@/features/activities/components/ActivityGearLink.vue'
import DefaultGearForm from '@/features/profile/components/DefaultGearForm.vue'
import i18n from '@/i18n'
import { FormDialog } from '@/components/ui/form-dialog'
import { fetchGearById } from '@/features/gears/services/gears'
import { setActivityGear as setActivityGearMock } from '@/features/activities/services/activities'
import { updateDefaultGear as updateDefaultGearMock } from '@/features/profile/services/defaultGear'
import { activityUuid, makeActivity, userUuid } from './fixtures/activity'

const SHOES = '00000000-0000-4000-8000-000000000010'
const TREADMILL = '00000000-0000-4000-8000-000000000011'
const BIKE = '00000000-0000-4000-8000-000000000020'

/** Builds a gear of a type. */
function makeGear(id: string, gearType: GearType, nickname: string): Gear {
  return {
    id,
    userId: userUuid(1),
    gearType,
    nickname,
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
}

const OPTIONS: Partial<Record<GearType, Gear[]>> = {
  shoes: [makeGear(SHOES, 'shoes', 'Road shoes')],
  treadmill: [makeGear(TREADMILL, 'treadmill', 'Gym treadmill')],
  bike: [makeGear(BIKE, 'bike', 'Road bike')],
}

vi.mock('@/features/activities/services/activities', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/services/activities')>()),
  setActivityGear: vi.fn<typeof setActivityGear>(),
}))

vi.mock('@/features/profile/services/defaultGear', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/profile/services/defaultGear')>()),
  updateDefaultGear: vi.fn<typeof updateDefaultGear>(),
}))

vi.mock('@/features/gears/services/gears', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/gears/services/gears')>()),
  fetchGearById: vi.fn<typeof fetchGearById>(),
}))
vi.mock('pinia', async (importOriginal) => ({
  ...(await importOriginal<typeof import('pinia')>()),
  storeToRefs: () => ({ isAuthenticated: ref(true) }),
}))
vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({}) }))

const { gearOptions } = await vi.hoisted(async () => {
  const { ref: vueRef } = await import('vue')
  return {
    gearOptions: vueRef<{
      gearsByType: Partial<Record<string, unknown[]>>
      isPending: boolean
      isError: boolean
      refetch: () => void
    }>({ gearsByType: {}, isPending: false, isError: false, refetch: () => undefined }),
  }
})

vi.mock('@/features/activities/composables/useActivityDetail', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/activities/composables/useActivityDetail')>()),
  useActivityGearOptionsQuery: () => gearOptions,
}))

vi.mock('@/features/gears/composables/useGears', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/gears/composables/useGears')>()),
  useGearQuery: () => ({ data: ref(undefined) }),
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped. */
const passthrough = { template: '<div><slot /></div>' }
const stubs = {
  Dialog: passthrough,
  DialogContent: passthrough,
  DialogHeader: passthrough,
  DialogTitle: passthrough,
  DialogDescription: passthrough,
  DialogFooter: passthrough,
  RouterLink: { props: ['to'], template: '<a><slot /></a>' },
}

beforeEach(() => {
  vi.clearAllMocks()
  gearOptions.value = {
    gearsByType: OPTIONS,
    isPending: false,
    isError: false,
    refetch: vi.fn<() => void>(),
  }
  vi.mocked(fetchGearById).mockImplementation((id) => {
    const gear = Object.values(OPTIONS)
      .flat()
      .find((option) => option.id === id)
    return Promise.resolve(
      gear ? { ...gear, totalDistance: 0, totalTime: 0, totalComponentsCost: 0 } : null,
    )
  })
})

describe('ActivityGearCard', () => {
  function mountCard(activity: Activity) {
    return mount(ActivityGearCard, {
      props: { activity },
      global: {
        plugins: [
          i18n,
          [
            VueQueryPlugin,
            { queryClient: new QueryClient({ defaultOptions: { queries: { retry: false } } }) },
          ],
        ],
        stubs,
      },
    })
  }

  it('offers one picker per gear type a treadmill run takes, seeded with the gear it carries', async () => {
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'treadmill_run', gearIds: [SHOES] }),
    )
    wrapper.findComponent(FormDialog).vm.$emit('update:open', true)
    await flushPromises()

    const [shoes, treadmill, ...rest] = wrapper.findAll('select')
    expect(rest).toEqual([])
    expect((shoes?.element as HTMLSelectElement | undefined)?.value).toBe(SHOES)
    expect(treadmill?.findAll('option').map((option) => option.text())).toEqual([
      i18n.global.t('activities.gear.notSet'),
      'Gym treadmill',
    ])
  })

  it('saves the shoes and the treadmill together', async () => {
    const activity = makeActivity({
      id: activityUuid(5),
      activityType: 'treadmill_run',
      gearIds: [SHOES],
    })
    vi.mocked(setActivityGearMock).mockResolvedValue({ ...activity, gearIds: [SHOES, TREADMILL] })
    const wrapper = mountCard(activity)
    const picker = wrapper.findComponent(FormDialog)
    picker.vm.$emit('update:open', true)
    await flushPromises()

    await wrapper.findAll('select')[1]?.setValue(TREADMILL)
    picker.vm.$emit('submit')
    await flushPromises()

    expect(setActivityGearMock).toHaveBeenCalledWith(activity, [SHOES, TREADMILL])
  })

  it('keeps the save disabled until the gear options load, then seeds the pickers with the carried gear', async () => {
    gearOptions.value = { ...gearOptions.value, gearsByType: {}, isPending: true }
    const wrapper = mountCard(
      makeActivity({
        id: activityUuid(5),
        activityType: 'treadmill_run',
        gearIds: [SHOES, TREADMILL],
      }),
    )
    const picker = wrapper.findComponent(FormDialog)
    picker.vm.$emit('update:open', true)
    await flushPromises()

    expect(picker.props('canSubmit')).toBe(false)
    expect(wrapper.findAll('select')).toHaveLength(0)

    gearOptions.value = { ...gearOptions.value, gearsByType: OPTIONS, isPending: false }
    await flushPromises()

    const values = wrapper
      .findAll('select')
      .map((select) => (select.element as HTMLSelectElement).value)
    expect(values).toEqual([SHOES, TREADMILL])
    expect(picker.props('canSubmit')).toBe(false)
  })

  it('keeps the picked gear when a failed refetch of the gear options is retried', async () => {
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'treadmill_run', gearIds: [SHOES] }),
    )
    const picker = wrapper.findComponent(FormDialog)
    picker.vm.$emit('update:open', true)
    await flushPromises()
    await wrapper.findAll('select')[1]?.setValue(TREADMILL)

    gearOptions.value = { ...gearOptions.value, isError: true }
    await flushPromises()
    gearOptions.value = { ...gearOptions.value, isError: false }
    await flushPromises()

    const values = wrapper
      .findAll('select')
      .map((select) => (select.element as HTMLSelectElement).value)
    expect(values).toEqual([SHOES, TREADMILL])
  })

  it('offers and keeps the carried gear that the gear options, read before it was created, do not hold', async () => {
    gearOptions.value = { ...gearOptions.value, gearsByType: { shoes: [], treadmill: [] } }
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'treadmill_run', gearIds: [SHOES] }),
    )
    const picker = wrapper.findComponent(FormDialog)
    picker.vm.$emit('update:open', true)
    await flushPromises()

    const shoes = wrapper.findAll('select')[0]
    expect((shoes?.element as HTMLSelectElement | undefined)?.value).toBe(SHOES)
    expect(shoes?.text()).toContain('Road shoes')
    expect(picker.props('canSubmit')).toBe(false)
    expect(wrapper.text()).not.toContain(i18n.global.t('activities.gear.unfitDropped'))
  })

  it('offers a retry when a carried gear the options do not hold cannot be read', async () => {
    gearOptions.value = { ...gearOptions.value, gearsByType: { shoes: [], treadmill: [] } }
    vi.mocked(fetchGearById).mockRejectedValue(new Error('offline'))
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'treadmill_run', gearIds: [SHOES] }),
    )
    const picker = wrapper.findComponent(FormDialog)
    picker.vm.$emit('update:open', true)
    await flushPromises()

    expect(picker.props('canSubmit')).toBe(false)
    expect(wrapper.text()).toContain(i18n.global.t('activities.gear.optionsError'))
  })

  it('offers a retry instead of the pickers when the gear options fail to load', async () => {
    const refetch = vi.fn<() => void>()
    gearOptions.value = { gearsByType: {}, isPending: false, isError: true, refetch }
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'treadmill_run', gearIds: [SHOES] }),
    )
    const picker = wrapper.findComponent(FormDialog)
    picker.vm.$emit('update:open', true)
    await flushPromises()

    expect(picker.props('canSubmit')).toBe(false)
    expect(wrapper.findAll('select')).toHaveLength(0)
    expect(wrapper.text()).toContain(i18n.global.t('activities.gear.optionsError'))
    const retry = wrapper
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('activities.gear.retry'))
    await retry?.trigger('click')
    expect(refetch).toHaveBeenCalled()
  })

  it('warns that saving drops the gear the activity type no longer takes', async () => {
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'run', gearIds: [SHOES, TREADMILL] }),
    )
    wrapper.findComponent(FormDialog).vm.$emit('update:open', true)
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.gear.unfitDropped'))
  })

  it('does not warn when every carried gear fits the activity type', async () => {
    const wrapper = mountCard(
      makeActivity({
        id: activityUuid(5),
        activityType: 'treadmill_run',
        gearIds: [SHOES, TREADMILL],
      }),
    )
    wrapper.findComponent(FormDialog).vm.$emit('update:open', true)
    await flushPromises()

    expect(wrapper.text()).not.toContain(i18n.global.t('activities.gear.unfitDropped'))
  })

  it('lists the carried gear in the order of the gear types the activity takes', () => {
    const wrapper = mountCard(
      makeActivity({
        id: activityUuid(5),
        activityType: 'treadmill_run',
        gearIds: [TREADMILL, SHOES],
      }),
    )

    expect(wrapper.findAllComponents(ActivityGearLink).map((link) => link.props('gearId'))).toEqual(
      [SHOES, TREADMILL],
    )
  })

  it('lists the gear of an activity whose type no longer takes any, without offering to change it', () => {
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'strength_training', gearIds: [BIKE] }),
    )

    expect(wrapper.findAll('a')).toHaveLength(1)
    expect(wrapper.find(`[aria-label="${i18n.global.t('activities.gear.change')}"]`).exists()).toBe(
      false,
    )
  })

  it('hides itself for an activity that takes no gear and carries none', () => {
    const wrapper = mountCard(
      makeActivity({ id: activityUuid(5), activityType: 'strength_training', gearIds: [] }),
    )

    expect(wrapper.html()).toBe('<!--v-if-->')
  })
})

describe('DefaultGearForm', () => {
  const defaultGear: DefaultGear = {
    id: userUuid(3),
    userId: userUuid(1),
    version: 4,
    assignments: { treadmill_run: [SHOES], ride: [BIKE] },
  }

  function mountForm() {
    return mount(DefaultGearForm, {
      props: { defaultGear, options: OPTIONS },
      global: { plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]], stubs },
    })
  }

  /** The select labelled with the given text. */
  function selectLabelled(wrapper: ReturnType<typeof mountForm>, label: string) {
    const target = wrapper.findAll('label').find((node) => node.text() === label)
    return wrapper.find(`#${target?.attributes('for') ?? 'missing'}`)
  }

  it('shows a selector for each gear type of a treadmill run, seeded from its default gear', () => {
    const wrapper = mountForm()
    const shoes = selectLabelled(wrapper, 'Treadmill run (Shoes)')
    const treadmill = selectLabelled(wrapper, 'Treadmill run (Treadmill)')

    expect((shoes.element as HTMLSelectElement).value).toBe(SHOES)
    expect(treadmill.exists()).toBe(true)
    expect(selectLabelled(wrapper, 'Ride').exists()).toBe(true)
  })

  it('saves every activity type, the picked gear of a treadmill run together and the cleared ones empty', async () => {
    vi.mocked(updateDefaultGearMock).mockResolvedValue(defaultGear)
    const wrapper = mountForm()

    await selectLabelled(wrapper, 'Treadmill run (Treadmill)').setValue(TREADMILL)
    const ride = selectLabelled(wrapper, 'Ride')
    ;(ride.element as HTMLSelectElement).selectedIndex = 0
    await ride.trigger('change')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    const saved = vi.mocked(updateDefaultGearMock).mock.lastCall?.[0]
    expect(saved?.version).toBe(4)
    expect(saved?.assignments.treadmill_run).toEqual([SHOES, TREADMILL])
    expect(saved?.assignments.ride).toEqual([])
    expect(saved?.assignments.run).toEqual([])
    expect(Object.keys(saved?.assignments ?? {})).toHaveLength(33)
  })
})
