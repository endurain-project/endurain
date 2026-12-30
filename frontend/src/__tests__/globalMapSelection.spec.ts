import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import type { ActivityTrack, Outing } from '@/features/activities/types'

import i18n from '@/i18n'
import GlobalMapSelection from '@/features/activities/components/GlobalMapSelection.vue'
import { activityUuid } from './fixtures/activity'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

/** An activity of the global map, a 10 km run on 1 July 2026 unless `overrides` say otherwise. */
function activity(n: number, overrides: Partial<ActivityTrack> = {}): ActivityTrack {
  return {
    activityId: activityUuid(n),
    activityType: 'run',
    name: `Run ${n}`,
    distance: 10_000,
    totalTimerTime: 3_600,
    startTime: '2026-07-01T07:00:00Z',
    endTime: '2026-07-01T08:00:00Z',
    startDate: '2026-07-01',
    endDate: '2026-07-01',
    lines: [],
    legTypes: [],
    detailLocked: false,
    ...overrides,
  }
}

/** Single-activity outings, as a click on a busy street selects them. */
const OUTINGS: Outing[] = Array.from({ length: 25 }, (_, n) => ({
  id: activityUuid(n + 1),
  journey: null,
  activities: [activity(n + 1)],
}))

/** Mounts a list of outings, headed as a selection unless `selection` is false. */
function mountSelection(outings: Outing[], selection = true) {
  return mount(GlobalMapSelection, {
    props: { outings, selection, units: 'metric' },
    global: {
      plugins: [i18n],
      stubs: { RouterLink: { template: '<a class="row"><slot /></a>' } },
    },
  })
}

/** A journey of the given activities, in order. */
function journeyOf(...activities: ActivityTrack[]): Outing {
  const id = activities[0]?.activityId ?? ''
  return {
    id,
    journey: {
      id,
      activityIds: activities.map((current) => current.activityId),
      startDate: '2026-07-01',
      endDate: '2026-07-02',
    },
    activities,
  }
}

/** The headline of the one journey listed: its number of activities, its dates and its distance. */
function journeyHeadline(wrapper: ReturnType<typeof mountSelection>): string {
  return wrapper.get('p.tabular-nums').text()
}

/** Presses "Show more". */
async function showMore(wrapper: ReturnType<typeof mountSelection>): Promise<void> {
  await wrapper
    .findAll('button')
    .find((button) => button.text() === i18n.global.t('activities.globalMap.panel.showMore'))
    ?.trigger('click')
}

describe('GlobalMapSelection', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('lists a busy selection a page at a time', async () => {
    const wrapper = mountSelection(OUTINGS)

    expect(wrapper.get('h2').text()).toBe(
      i18n.global.t('activities.globalMap.panel.selected', { count: 25 }),
    )
    expect(wrapper.findAll('a.row')).toHaveLength(10)

    await showMore(wrapper)

    expect(wrapper.findAll('a.row')).toHaveLength(20)
  })

  it("lists each activity's name, start date, distance and moving time from its track", () => {
    const row = mountSelection(OUTINGS.slice(0, 1)).get('a.row')

    expect(row.text()).toContain('Run 1')
    expect(row.text()).toContain('Jul 1, 2026 · 10.00 km · 1:00:00')
  })

  it('starts over at the first page on a new selection', async () => {
    const wrapper = mountSelection(OUTINGS)
    await showMore(wrapper)

    await wrapper.setProps({ outings: OUTINGS.slice(5) })

    expect(wrapper.findAll('a.row')).toHaveLength(10)
  })

  it('keeps its page when the same outings are listed again', async () => {
    const wrapper = mountSelection(OUTINGS)
    await showMore(wrapper)

    await wrapper.setProps({ outings: OUTINGS.map((outing) => ({ ...outing })) })

    expect(wrapper.findAll('a.row')).toHaveLength(20)
  })

  it('clears on request', async () => {
    const wrapper = mountSelection(OUTINGS.slice(0, 1))

    await wrapper
      .get(`[aria-label="${i18n.global.t('activities.globalMap.panel.clear')}"]`)
      .trigger('click')

    expect(wrapper.emitted('clear')).toHaveLength(1)
  })

  it("adds up a journey's distance", () => {
    const wrapper = mountSelection([journeyOf(activity(1), activity(2))], false)

    expect(journeyHeadline(wrapper)).toContain('20.00 km')
  })

  it("adds up a journey's distance in kilometres when it starts with a swim", () => {
    const swim = activity(1, { activityType: 'open_water_swimming', distance: 1_500 })
    const wrapper = mountSelection([journeyOf(swim, activity(2, { distance: 40_000 }))], false)

    expect(journeyHeadline(wrapper)).toContain('41.50 km')
  })

  it('dates a journey by its first and last day in a time zone west of UTC', () => {
    vi.stubEnv('TZ', 'America/Los_Angeles')
    const wrapper = mountSelection([journeyOf(activity(1), activity(2))], false)

    expect(journeyHeadline(wrapper)).toContain(
      i18n.global.t('activities.globalMap.panel.journeyDates', {
        start: 'Jul 1, 2026',
        end: 'Jul 2, 2026',
      }),
    )
  })

  it('has no heading or clear button for a list that is not a selection', () => {
    const wrapper = mountSelection(OUTINGS.slice(0, 1), false)

    expect(wrapper.find('header').exists()).toBe(false)
    expect(wrapper.findAll('a.row')).toHaveLength(1)
  })
})
