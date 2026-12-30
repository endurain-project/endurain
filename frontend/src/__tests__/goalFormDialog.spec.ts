import { beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { Goal } from '@/features/goals/types'

import { HttpError, apiFetch } from '@/services/http'
import i18n from '@/i18n'
import GoalFormDialog from '@/features/goals/components/GoalFormDialog.vue'
import GoalListItem from '@/features/goals/components/GoalListItem.vue'

// Only the network seam is replaced; the real `HttpError` stays so `instanceof` checks hold.
vi.mock('@/services/http', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/http')>()),
  apiFetch: vi.fn<typeof apiFetch>(),
}))

/** Passthrough stub so the reka-ui portal/focus-trap is skipped and the form renders inline. */
const passthrough = { template: '<div><slot /></div>' }

describe('GoalFormDialog', () => {
  it('explains why Save is disabled when the target is 0', async () => {
    const wrapper = mount(GoalFormDialog, {
      props: { open: false, goal: null, units: 'metric' },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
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
    const message = 'Enter a value greater than 0.'

    expect(wrapper.text()).not.toContain(message)

    await wrapper.get('input[type="number"]').setValue('0')

    expect(wrapper.text()).toContain(message)
  })

  it('shows a 422 on the target field instead of a toast', async () => {
    vi.mocked(apiFetch).mockRejectedValue(
      new HttpError(
        422,
        'Unprocessable Content',
        null,
        'urn:endurain:error:validation-failed',
        null,
        [{ field: 'body.goal_distance', message: 'm', type: 'less_than_equal' }],
      ),
    )
    const wrapper = mount(GoalFormDialog, {
      props: { open: false, goal: null, units: 'metric' },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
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
    const type = wrapper.findAll('select')[2]!
    await type.setValue('distance')
    await wrapper.get('input[type="number"]').setValue('999999')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('app.fieldError.tooLarge'))
    expect(wrapper.emitted('error')).toBeUndefined()
  })
})

describe('swim goal distances', () => {
  const swimGoal: Goal = {
    id: '00000000-0000-4000-8000-000000000003',
    userId: '00000000-0000-4000-8000-000000000007',
    version: 4,
    interval: 'weekly',
    activityType: 'swim',
    goalType: 'distance',
    calories: null,
    activitiesNumber: null,
    distanceMeters: 1372,
    elevationMeters: null,
    durationSeconds: null,
  }

  /** Mounts the dialog and opens it. */
  async function openDialog(goal: Goal | null, units: 'metric' | 'imperial') {
    const wrapper = mount(GoalFormDialog, {
      props: { open: false, goal, units },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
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
    return {
      wrapper,
      interval: wrapper.findAll('select')[0]!,
      activityType: wrapper.findAll('select')[1]!,
      distance: wrapper.get<HTMLInputElement>('input[type="number"]'),
    }
  }

  /** Submits the form and returns the distance it sent. */
  async function submittedDistance(
    wrapper: Awaited<ReturnType<typeof openDialog>>['wrapper'],
  ): Promise<unknown> {
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    const init = vi.mocked(apiFetch).mock.calls[0]![1] as { body: string }
    return (JSON.parse(init.body) as Record<string, unknown>).goal_distance
  }

  beforeEach(() => {
    vi.mocked(apiFetch).mockReset()
  })

  it.each([
    ['metric', 'Distance (m)', 1500],
    ['imperial', 'Distance (yd)', 1372],
  ] as const)('are entered in the pool unit in %s', async (units, label, meters) => {
    const { wrapper, activityType, distance } = await openDialog(null, units)
    await activityType.setValue('swim')
    await distance.setValue('1500')

    expect(wrapper.text()).toContain(label)
    expect(await submittedDistance(wrapper)).toBe(meters)
  })

  it('keep the distance already typed when the activity type changes the unit', async () => {
    const { wrapper, activityType, distance } = await openDialog(null, 'metric')
    await distance.setValue('1.5')
    await activityType.setValue('swim')
    expect(distance.element.value).toBe('1500')

    await activityType.setValue('bike')
    expect(distance.element.value).toBe('1.5')
    expect(await submittedDistance(wrapper)).toBe(1500)
  })

  it('leave an empty distance empty when the activity type changes the unit', async () => {
    const { activityType, distance } = await openDialog(null, 'metric')
    await activityType.setValue('swim')

    expect(distance.element.value).toBe('')
  })

  it('keep the stored metres when the distance is not edited', async () => {
    const { wrapper, interval, activityType, distance } = await openDialog(swimGoal, 'imperial')
    expect(distance.element.value).toBe('1500')

    await interval.setValue('monthly')
    await activityType.setValue('run')
    expect(distance.element.value).toBe('0.85')
    expect(await submittedDistance(wrapper)).toBe(1372)
  })

  it.each([
    ['metric', '1372 m'],
    ['imperial', '1500 yd'],
  ] as const)('are listed in the pool unit in %s', (units, expected) => {
    const wrapper = mount(GoalListItem, {
      props: { goal: swimGoal, units },
      global: { plugins: [i18n] },
    })

    expect(wrapper.text()).toContain(expected)
  })
})
