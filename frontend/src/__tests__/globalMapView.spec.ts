import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, ref, type Component } from 'vue'

import type { ActivityTrack } from '@/features/activities/types'

import i18n from '@/i18n'
import { activityTrackColors } from '@/components/ui/activity-type-badge'
import GlobalMapPanel from '@/features/activities/components/GlobalMapPanel.vue'
import GlobalMapTimeline from '@/features/activities/components/GlobalMapTimeline.vue'
import GlobalMapView from '@/features/activities/views/GlobalMapView.vue'
import { activityUuid } from './fixtures/activity'

const { tracksQuery } = vi.hoisted(() => ({
  tracksQuery: {
    data: undefined as unknown as import('vue').Ref<ActivityTrack[] | undefined>,
    detailDays: undefined as unknown as import('vue').Ref<number | null>,
    isPending: undefined as unknown as import('vue').Ref<boolean>,
    isError: undefined as unknown as import('vue').Ref<boolean>,
    retry: undefined as unknown as () => Promise<unknown>,
  },
}))

vi.mock('@/features/activities/composables/useActivities', () => ({
  useActivityTracksQuery: () => tracksQuery,
}))
vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

const TRACK: ActivityTrack = {
  activityId: activityUuid(1),
  activityType: 'run',
  name: 'Run',
  distance: 10_000,
  totalTimerTime: 3_600,
  startTime: '2026-07-01T07:00:00Z',
  endTime: '2026-07-01T08:00:00Z',
  startDate: '2026-07-01',
  endDate: '2026-07-01',
  lines: [
    {
      activityType: 'run',
      points: [
        { lat: 45, lng: 6 },
        { lat: 45.1, lng: 6.1 },
      ],
    },
  ],
  legTypes: [],
  detailLocked: false,
}

/**
 * Mounts the view over the tracks query in the given state; the map itself is stubbed, by `canvas` when given.
 */
function mountView(
  state: {
    data?: ActivityTrack[]
    detailDays?: number
    isPending?: boolean
    isError?: boolean
  },
  canvas: Component | true = true,
) {
  tracksQuery.data = ref(state.data)
  tracksQuery.detailDays = ref(state.detailDays ?? null)
  tracksQuery.isPending = ref(state.isPending ?? false)
  tracksQuery.isError = ref(state.isError ?? false)
  return mount(GlobalMapView, {
    global: { plugins: [i18n], stubs: { GlobalMapCanvas: canvas } },
  })
}

/** A map stub that can be fitted back to its tracks, for a view that refits it. */
function recenteringCanvas(recenter = vi.fn<() => void>()): Component {
  return defineComponent({
    setup: (_, { expose }) => expose({ recenter }),
    template: '<div />',
  })
}

/** The button that reads the tracks again. */
function retryButton(wrapper: ReturnType<typeof mountView>) {
  const button = wrapper
    .findAll('button')
    .find((candidate) => candidate.text() === i18n.global.t('app.error.retry'))
  if (!button) {
    throw new Error('no retry button')
  }
  return button
}

describe('GlobalMapView', () => {
  beforeEach(() => {
    tracksQuery.retry = vi.fn<() => Promise<unknown>>()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('heads the page with its title and subtitle', () => {
    const wrapper = mountView({ isPending: true })

    expect(wrapper.get('h1').text()).toBe(i18n.global.t('activities.globalMap.title'))
    expect(wrapper.get('header p').text()).toBe(i18n.global.t('activities.globalMap.subtitle'))
  })

  it('shows a busy placeholder while the tracks load', () => {
    const wrapper = mountView({ isPending: true })

    expect(wrapper.find('[aria-busy="true"]').exists()).toBe(true)
    expect(wrapper.findComponent({ name: 'GlobalMapCanvas' }).exists()).toBe(false)
  })

  it('shows the error with a retry that reads the tracks again', async () => {
    const wrapper = mountView({ isError: true })

    expect(wrapper.get('[role="alert"]').text()).toContain(
      i18n.global.t('activities.globalMap.error'),
    )
    await retryButton(wrapper).trigger('click')
    expect(tracksQuery.retry).toHaveBeenCalledOnce()
  })

  it('tells the viewer how tracks appear when there is none', () => {
    const wrapper = mountView({ data: [] })

    expect(wrapper.text()).toContain(i18n.global.t('activities.globalMap.empty.title'))
    expect(wrapper.findComponent({ name: 'GlobalMapCanvas' }).exists()).toBe(false)
  })

  it("draws each leg of a multisport activity in its sport's colour, and its dot in the multisport one", () => {
    const colors = activityTrackColors()
    const swim = [
      { lat: 45, lng: 6 },
      { lat: 45.01, lng: 6 },
    ]
    const ride = [
      { lat: 45.01, lng: 6 },
      { lat: 45.1, lng: 6.1 },
    ]
    const race: ActivityTrack = {
      ...TRACK,
      activityType: 'multisport',
      lines: [
        { activityType: 'open_water_swimming', points: swim },
        { activityType: 'ride', points: ride },
      ],
      legTypes: ['open_water_swimming', 'ride'],
    }

    const wrapper = mountView({ data: [race] })

    expect(wrapper.findComponent({ name: 'GlobalMapCanvas' }).props('tracks')).toEqual([
      {
        id: race.activityId,
        color: colors.multisport,
        lines: [
          { points: swim, color: colors.swimming },
          { points: ride, color: colors.cycling },
        ],
      },
    ])
  })

  it('says how far back routes are drawn, and gives the map only those', () => {
    const locked = { ...TRACK, activityId: activityUuid(2), lines: [], detailLocked: true }

    const wrapper = mountView({ data: [TRACK, locked], detailDays: 30 })

    expect(wrapper.get('[data-testid="detail-locked"]').text()).toBe(
      'Detail is available for the last 30 days.',
    )
    const drawn = wrapper.findComponent({ name: 'GlobalMapCanvas' }).props('tracks')
    expect(drawn.map((track: { id: string }) => track.id)).toEqual([TRACK.activityId])
    expect(wrapper.getComponent(GlobalMapPanel).props('activityCount')).toBe(2)
  })

  it('says nothing of the detail while every route is drawn', () => {
    const wrapper = mountView({ data: [TRACK], detailDays: 30 })

    expect(wrapper.find('[data-testid="detail-locked"]').exists()).toBe(false)
  })

  it('labels a week by its first and last day in a time zone west of UTC', async () => {
    vi.stubEnv('TZ', 'America/Los_Angeles')
    const wrapper = mountView({ data: [TRACK] }, recenteringCanvas())

    wrapper.getComponent(GlobalMapTimeline).vm.$emit('update:size', 'week')
    await flushPromises()

    expect(wrapper.getComponent(GlobalMapTimeline).props('label')).toBe(
      i18n.global.t('activities.globalMap.weekRange', {
        start: 'Jun 29, 2026',
        end: 'Jul 5, 2026',
      }),
    )
  })

  it('keeps the map shown when reading the tracks again fails, and offers a retry', async () => {
    const wrapper = mountView({ data: [TRACK], isError: true })

    expect(wrapper.findComponent({ name: 'GlobalMapCanvas' }).exists()).toBe(true)
    expect(wrapper.text()).toContain(i18n.global.t('activities.globalMap.refreshError'))
    await retryButton(wrapper).trigger('click')
    expect(tracksQuery.retry).toHaveBeenCalledOnce()
  })

  it('fits the map to what it shows when the panel switches between activities and journeys', async () => {
    const recenter = vi.fn<() => void>()
    const wrapper = mountView({ data: [TRACK] }, recenteringCanvas(recenter))

    wrapper.getComponent(GlobalMapPanel).vm.$emit('update:journeysOnly', true)
    await flushPromises()

    expect(recenter).toHaveBeenCalledOnce()
  })
})
