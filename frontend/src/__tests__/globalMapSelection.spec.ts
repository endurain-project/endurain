import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { Outing } from '@/features/activities/types'

import i18n from '@/i18n'
import GlobalMapSelection from '@/features/activities/components/GlobalMapSelection.vue'
import { fetchActivity } from '@/features/activities/services/activities'
import { activityUuid, makeActivity } from './fixtures/activity'

vi.mock('@/features/activities/services/activities', () => ({
  fetchActivity: vi.fn<typeof fetchActivity>(),
}))

/** Single-activity outings, as a click on a busy street selects them. */
const OUTINGS: Outing[] = Array.from({ length: 25 }, (_, n) => ({
  id: activityUuid(n + 1),
  journey: null,
  activityIds: [activityUuid(n + 1)],
}))

/** Mounts a list of outings, headed as a selection unless `selection` is false. */
function mountSelection(outings: Outing[], selection = true) {
  return mount(GlobalMapSelection, {
    props: { outings, selection, units: 'metric' },
    global: {
      plugins: [i18n, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      stubs: { RouterLink: { template: '<a class="row"><slot /></a>' } },
    },
  })
}

/** A journey of the given activities, in order. */
function journeyOf(...activityIds: string[]): Outing {
  const id = activityIds[0] ?? ''
  return {
    id,
    journey: { id, activityIds, startDate: '2026-07-01', endDate: '2026-07-02' },
    activityIds,
  }
}

/** The headline of the one journey listed: its number of activities, its dates and its distance. */
function journeyHeadline(wrapper: ReturnType<typeof mountSelection>): string {
  return wrapper.get('p.tabular-nums').text()
}

describe('GlobalMapSelection', () => {
  beforeEach(() => {
    vi.mocked(fetchActivity).mockReset()
    vi.mocked(fetchActivity).mockImplementation(async (id) =>
      makeActivity({ id, name: `Run ${id.slice(-2)}` }),
    )
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('lists a busy selection a page at a time and reads only the listed activities', async () => {
    const wrapper = mountSelection(OUTINGS)
    await flushPromises()

    expect(wrapper.get('h2').text()).toBe(
      i18n.global.t('activities.globalMap.panel.selected', { count: 25 }),
    )
    expect(wrapper.findAll('a.row')).toHaveLength(10)
    expect(fetchActivity).toHaveBeenCalledTimes(10)

    const showMore = wrapper
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('activities.globalMap.panel.showMore'))
    await showMore?.trigger('click')
    await flushPromises()

    expect(wrapper.findAll('a.row')).toHaveLength(20)
    expect(fetchActivity).toHaveBeenCalledTimes(20)
  })

  it('starts over at the first page on a new selection', async () => {
    const wrapper = mountSelection(OUTINGS)
    await flushPromises()
    const showMore = wrapper
      .findAll('button')
      .find((button) => button.text() === i18n.global.t('activities.globalMap.panel.showMore'))
    await showMore?.trigger('click')

    await wrapper.setProps({ outings: OUTINGS.slice(5) })
    await flushPromises()

    expect(wrapper.findAll('a.row')).toHaveLength(10)
  })

  it('says when an activity cannot be read, and clears on request', async () => {
    vi.mocked(fetchActivity).mockResolvedValue(null)
    const wrapper = mountSelection(OUTINGS.slice(0, 1))
    await flushPromises()

    expect(wrapper.text()).toContain(i18n.global.t('activities.globalMap.panel.loadFailed'))

    await wrapper
      .get(`[aria-label="${i18n.global.t('activities.globalMap.panel.clear')}"]`)
      .trigger('click')
    expect(wrapper.emitted('clear')).toHaveLength(1)
  })

  it("adds up a journey's distance once its activities are read", async () => {
    const wrapper = mountSelection([journeyOf(activityUuid(1), activityUuid(2))], false)
    await flushPromises()

    expect(journeyHeadline(wrapper)).toContain('20.00')
  })

  it('adds up the activities of a journey that are read when one of them cannot be', async () => {
    vi.mocked(fetchActivity).mockImplementation(async (id) =>
      id === activityUuid(2) ? null : makeActivity({ id }),
    )
    const wrapper = mountSelection([journeyOf(activityUuid(1), activityUuid(2))], false)
    await flushPromises()

    expect(journeyHeadline(wrapper)).toContain('10.00')
    expect(wrapper.text()).toContain(i18n.global.t('activities.globalMap.panel.loadFailed'))
  })

  it('dates a journey by its first and last day in a time zone west of UTC', async () => {
    vi.stubEnv('TZ', 'America/Los_Angeles')
    const wrapper = mountSelection([journeyOf(activityUuid(1), activityUuid(2))], false)
    await flushPromises()

    expect(journeyHeadline(wrapper)).toContain(
      i18n.global.t('activities.globalMap.panel.journeyDates', {
        start: 'Jul 1, 2026',
        end: 'Jul 2, 2026',
      }),
    )
  })

  it('has no heading or clear button for a list that is not a selection', async () => {
    const wrapper = mountSelection(OUTINGS.slice(0, 1), false)
    await flushPromises()

    expect(wrapper.find('header').exists()).toBe(false)
    expect(wrapper.findAll('a.row')).toHaveLength(1)
  })
})
