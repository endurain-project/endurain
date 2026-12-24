import { describe, expect, it } from 'vitest'

import type { LegRoute, TrackColors } from '@/features/activities/utils/activityMap'

import { legsRouteTrack, singleRouteTrack } from '@/features/activities/utils/activityMap'

const COLORS: TrackColors = {
  running: '#run',
  cycling: '#bike',
  swimming: '#swim',
  hiking: '#hike',
  multisport: '#multi',
  other: '#other',
}

const SWIM: LegRoute = {
  id: 'swim',
  activityType: 'open_water_swimming',
  points: [
    { lat: 1, lng: 1 },
    { lat: 1, lng: 2 },
  ],
}
const T1: LegRoute = { id: 't1', activityType: 'transition', points: [] }
const BIKE: LegRoute = {
  id: 'bike',
  activityType: 'ride',
  points: [
    { lat: 3, lng: 1 },
    { lat: 3, lng: 2 },
  ],
}
const RUN: LegRoute = { id: 'run', activityType: 'run', points: [{ lat: 5, lng: 1 }] }
const LEGS = [SWIM, T1, BIKE, RUN]

describe('singleRouteTrack', () => {
  it("draws one line in the colour of the activity's sport, marked at its ends", () => {
    const points = [
      { lat: 1, lng: 1 },
      { lat: 2, lng: 2 },
      { lat: 3, lng: 3 },
    ]

    expect(singleRouteTrack('trail_run', points, COLORS)).toEqual({
      lines: [{ points, color: '#run' }],
      start: { lat: 1, lng: 1 },
      finish: { lat: 3, lng: 3 },
    })
  })

  it('is null without points', () => {
    expect(singleRouteTrack('ride', [], COLORS)).toBeNull()
  })
})

describe('legsRouteTrack', () => {
  it("draws each leg that has points in its sport's colour, marked at the ends of the race", () => {
    expect(legsRouteTrack(LEGS, null, COLORS)).toEqual({
      lines: [
        { points: SWIM.points, color: '#swim', muted: false },
        { points: BIKE.points, color: '#bike', muted: false },
        { points: RUN.points, color: '#run', muted: false },
      ],
      start: { lat: 1, lng: 1 },
      finish: { lat: 5, lng: 1 },
    })
  })

  it('marks the race ends at the first and last legs that have points', () => {
    const track = legsRouteTrack([T1, BIKE, { ...RUN, points: [] }], null, COLORS)

    expect(track?.start).toEqual({ lat: 3, lng: 1 })
    expect(track?.finish).toEqual({ lat: 3, lng: 2 })
  })

  it("on a leg's page mutes the other legs and marks the ends of that leg", () => {
    expect(legsRouteTrack(LEGS, 'bike', COLORS)).toEqual({
      lines: [
        { points: SWIM.points, color: '#swim', muted: true },
        { points: BIKE.points, color: '#bike', muted: false },
        { points: RUN.points, color: '#run', muted: true },
      ],
      start: { lat: 3, lng: 1 },
      finish: { lat: 3, lng: 2 },
    })
  })

  it('is null on the page of a leg without points', () => {
    expect(legsRouteTrack(LEGS, 't1', COLORS)).toBeNull()
  })

  it('is null when no leg has points', () => {
    expect(legsRouteTrack([T1, { ...BIKE, points: [] }], null, COLORS)).toBeNull()
  })
})
