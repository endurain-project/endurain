import { describe, expect, it, vi } from 'vitest'
import { render } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'

import type { MapPin, MapTrack } from '@/composables/useMapProvider'
import type { ActivityMedia, ActivityStreams } from '@/features/activities/types'

import ActivityGallery from '@/features/activities/components/ActivityGallery.vue'
import ActivityMap from '@/features/activities/components/ActivityMap.vue'
import { photoPoint, type TimedRoute } from '@/features/activities/utils/photos'
import i18n from '@/i18n'
import { queryKeys } from '@/services/queryKeys'
import { activityUuid } from './fixtures/activity'

vi.mock('@/features/auth/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true }) }))

const ACTIVITY_ID = activityUuid(1)

function photo(overrides: Partial<ActivityMedia> = {}): ActivityMedia {
  return {
    id: activityUuid(10),
    activityId: ACTIVITY_ID,
    url: '/photo.webp',
    latitude: null,
    longitude: null,
    takenAt: null,
    ...overrides,
  }
}

/** A route of three samples, ten seconds apart, that starts at a latitude and moves north. */
function route(startTime: string | null, latitude: number): TimedRoute {
  const streams: ActivityStreams = {
    offsetsMs: [0, 10_000, 20_000],
    latitude: [latitude, latitude + 1, latitude + 2],
    longitude: [0, 0, 0],
    elevation: null,
    heartRate: null,
    power: null,
    cadence: null,
    speed: null,
    pace: null,
    temperature: null,
    distance: null,
    hrZones: null,
    powerZones: null,
    paceZones: null,
    decouplingPercent: null,
  }
  return { startTime, streams }
}

const RIDE = route('2024-05-01T07:00:00Z', 10)

describe('photoPoint', () => {
  it('is where the photo says it was taken, whatever its time', () => {
    const placed = photo({ latitude: 38.7, longitude: -9.1, takenAt: '2024-05-01T07:00:10Z' })
    expect(photoPoint(placed, [RIDE])).toEqual({ lat: 38.7, lng: -9.1 })
    expect(photoPoint(photo({ latitude: 0, longitude: 0 }), [])).toEqual({ lat: 0, lng: 0 })
  })

  it('is otherwise where the activity was at that time, in any zone', () => {
    expect(photoPoint(photo({ takenAt: '2024-05-01T07:00:11Z' }), [RIDE])?.lat).toBe(11)
    expect(photoPoint(photo({ takenAt: '2024-05-01T09:00:20+02:00' }), [RIDE])?.lat).toBe(12)
  })

  it('is on the leg that was under way', () => {
    const legs = [RIDE, route('2024-05-01T07:01:00Z', 50)]
    expect(photoPoint(photo({ takenAt: '2024-05-01T07:01:10Z' }), legs)?.lat).toBe(51)
  })

  it.each([
    ['before the start', '2024-05-01T06:59:59Z'],
    ['after the end', '2024-05-01T07:00:21Z'],
    ['at an unknown time', null],
  ])('is none for a photo taken %s', (_, takenAt) => {
    expect(photoPoint(photo({ takenAt }), [RIDE])).toBeNull()
  })

  it('is none when the start of the activity is not known', () => {
    expect(photoPoint(photo({ takenAt: '2024-05-01T07:00:10Z' }), [route(null, 10)])).toBeNull()
  })
})

describe('the photos on the map of an activity', () => {
  const track: MapTrack = { lines: [{ points: [{ lat: 10, lng: 0 }], color: '#000' }] }
  const recordPin = { id: '5k', point: { lat: 1, lng: 1 }, label: '5 km' } as MapPin
  const placed = photo({ id: activityUuid(11), url: '/placed.webp', latitude: 1, longitude: 2 })
  const timed = photo({
    id: activityUuid(12),
    url: '/timed.webp',
    takenAt: '2024-05-01T07:00:10Z',
  })
  const unplaced = photo({ id: activityUuid(13), url: '/unplaced.webp' })

  async function mountGallery() {
    const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } })
    queryClient.setQueryData(queryKeys.activities.media(ACTIVITY_ID), [unplaced, placed, timed])
    const wrapper = mount(ActivityGallery, {
      props: { activityId: ACTIVITY_ID, track, pins: [recordPin], photoRoutes: [RIDE] },
      global: {
        plugins: [i18n, [VueQueryPlugin, { queryClient }]],
        stubs: { ActivityMap: true },
      },
    })
    await flushPromises()
    return { wrapper, map: wrapper.getComponent(ActivityMap) }
  }

  it('are pinned after the records, without those that have no place', async () => {
    const { map } = await mountGallery()

    expect(map.props('pins')?.map(({ id, point }) => ({ id, point }))).toEqual([
      { id: '5k', point: { lat: 1, lng: 1 } },
      { id: placed.id, point: { lat: 1, lng: 2 } },
      { id: timed.id, point: { lat: 11, lng: 0 } },
    ])
  })

  it('show the photo, drawn as the map does, outside the app', async () => {
    const { map } = await mountGallery()
    const element = document.createElement('div')

    render(map.props('pins')![1]!.content(), element)

    expect(element.querySelector('img')?.getAttribute('src')).toContain('placed.webp')
  })

  it('open in the photo viewer, and tell the page nothing', async () => {
    const { wrapper, map } = await mountGallery()

    map.vm.$emit('pinHover', timed.id)
    map.vm.$emit('pinSelect', timed.id)
    await flushPromises()

    const viewer = document.querySelector('[role="dialog"]')
    expect(viewer?.querySelector('img')?.getAttribute('src')).toContain('timed.webp')
    expect(wrapper.emitted('pinSelect')).toBeUndefined()
    expect(wrapper.emitted('pinHover')).toEqual([[null]])
    wrapper.unmount()
  })

  it('leave the record pins to the page', async () => {
    const { wrapper, map } = await mountGallery()

    map.vm.$emit('pinHover', '5k')
    map.vm.$emit('pinSelect', '5k')

    expect(wrapper.emitted('pinHover')).toEqual([['5k']])
    expect(wrapper.emitted('pinSelect')).toEqual([['5k']])
  })
})
