import { describe, expect, it } from 'vitest'

import type { ActivityStreams } from '@/features/activities/types'

import {
  keptSpan,
  keptSpanParts,
  keptTrackPoints,
  profileChannel,
  recordingBounds,
  snapToSample,
  withTrimPreview,
} from '@/features/activities/utils/trim'

import { makeActivity, makeTrimPreview } from './fixtures/activity'

/** A 60 s series sampled every 10 s, its distance counting 80 m per step. */
function streams(overrides: Partial<ActivityStreams> = {}): ActivityStreams {
  return {
    offsetsMs: [0, 10_000, 20_000, 30_000, 40_000, 50_000],
    latitude: null,
    longitude: null,
    elevation: [10, 11, 12, 13, 14, 15],
    heartRate: [140, 142, 145, 150, 155, 160],
    power: null,
    cadence: null,
    speed: null,
    pace: null,
    temperature: null,
    distance: [0, 80, 160, 240, 320, 400],
    hrZones: null,
    powerZones: null,
    paceZones: null,
    decouplingPercent: null,
    ...overrides,
  }
}

const join = (value: string, unit: string | null): string => (unit ? `${value} ${unit}` : value)

describe('trim windows', () => {
  it('measures a pick off a whole recording from the recording start', () => {
    const activity = makeActivity({ trimStartMs: null, trimEndMs: null })

    expect(recordingBounds(activity, 10_000, 40_000)).toEqual({ startMs: 10_000, endMs: 40_000 })
  })

  it('measures a pick off an already trimmed series from the recording start', () => {
    // The series shown starts at its first kept sample, so a pick of 0 is the recording's 20 s.
    const activity = makeActivity({ trimStartMs: 20_000, trimEndMs: 50_000 })

    expect(recordingBounds(activity, 0, 15_000)).toEqual({ startMs: 20_000, endMs: 35_000 })
  })

  it('counts the kept stretch from the first and last sample inside it', () => {
    const span = keptSpan(streams(), 10_000, 40_000)

    expect(span).toEqual({ seconds: 30, meters: 240 })
  })

  it('has no distance to report when the activity counts none', () => {
    const span = keptSpan(streams({ distance: null }), 10_000, 40_000)

    expect(span).toEqual({ seconds: 30, meters: null })
  })

  it('reports the samples a window keeps rather than the window it was asked for', () => {
    // A window of 12 s to 37 s keeps the samples at 20 s and 30 s, so that is the stretch the server
    // writes: what the two samples say, not the 25 s the drag covered.
    const span = keptSpan(streams(), 12_000, 37_000)

    expect(span).toEqual({ seconds: 10, meters: 80 })
  })

  it('has nothing to report for a window that keeps no sample', () => {
    expect(keptSpan(streams(), 61_000, 90_000)).toEqual({ seconds: 0, meters: null })
  })

  it('formats the kept stretch for the caption, leaving the distance out when there is none', () => {
    expect(keptSpanParts(keptSpan(streams(), 10_000, 40_000), 'run', 'metric', join)).toEqual({
      duration: '00:30',
      distance: '0.24 km',
    })
    expect(
      keptSpanParts(keptSpan(streams({ distance: null }), 10_000, 40_000), 'run', 'metric', join),
    ).toEqual({ duration: '00:30', distance: null })
  })
})

describe('the trim strip profile', () => {
  it('draws the first channel the activity has samples for', () => {
    expect(profileChannel(streams())).toEqual([140, 142, 145, 150, 155, 160])
    expect(profileChannel(streams({ heartRate: null }))).toEqual([10, 11, 12, 13, 14, 15])
  })

  it('has no profile for a series whose channels are empty or all missing', () => {
    expect(profileChannel(streams({ heartRate: null, elevation: null }))).toBeNull()
    expect(profileChannel(streams({ heartRate: [null, null, null, null, null, null] }))).toEqual([
      10, 11, 12, 13, 14, 15,
    ])
  })
})

describe('snapping a handle to a sample', () => {
  it('moves an offset to the sample nearest it', () => {
    const offsets = [0, 10_000, 20_000]

    expect(snapToSample(offsets, 13_000)).toBe(10_000)
    expect(snapToSample(offsets, 17_000)).toBe(20_000)
  })

  it('leaves an offset alone when the series has no samples to move it to', () => {
    expect(snapToSample([], 5_000)).toBe(5_000)
  })
})

describe('the map preview of a draft trim', () => {
  const positioned = (overrides: Partial<ActivityStreams> = {}): ActivityStreams => ({
    ...streams(),
    latitude: [51.9, 51.91, 51.92, 51.93, 51.94, 51.95],
    longitude: [4.2, 4.21, 4.22, 4.23, 4.24, 4.25],
    ...overrides,
  })

  it('hands back the positions of the samples a window keeps', () => {
    expect(keptTrackPoints(positioned(), 10_000, 30_000)).toEqual([
      { lat: 51.91, lng: 4.21 },
      { lat: 51.92, lng: 4.22 },
      { lat: 51.93, lng: 4.23 },
    ])
  })

  it('has nothing to draw for a series with no positions', () => {
    expect(keptTrackPoints(streams(), 0, 50_000)).toEqual([])
  })

  it('leaves out a sample missing one of its coordinates', () => {
    const series = positioned({ latitude: [51.9, null, 51.92, 51.93, 51.94, 51.95] })

    expect(keptTrackPoints(series, 0, 20_000)).toEqual([
      { lat: 51.9, lng: 4.2 },
      { lat: 51.92, lng: 4.22 },
    ])
  })
})

describe('the figures of a draft trim for the metric tiles', () => {
  it('reads the activity as it stands while nothing is drafted', () => {
    const activity = makeActivity({ distance: 10_000, averageHr: 150 })

    expect(withTrimPreview(activity, null)).toEqual(activity)
  })

  it('says what the stretch would give, for every figure the tiles read', () => {
    const activity = makeActivity({
      distance: 10_000,
      totalTimerTime: 3500,
      totalElapsedTime: 3600,
      pace: 0.3,
      elevationGain: 120,
      averageHr: 150,
      maxHr: 175,
      calories: 600,
      caloriesMethod: 'recorded',
    })

    const previewed = withTrimPreview(activity, makeTrimPreview())

    expect(previewed).toMatchObject({
      distance: 5000,
      totalTimerTime: 1750,
      totalElapsedTime: 1800,
      pace: 0.35,
      elevationGain: 60,
      averageHr: 152,
      maxHr: 168,
      calories: 300,
      caloriesMethod: 'heart_rate',
    })
  })

  it('keeps what a preview has no say about, so the tiles still name the activity', () => {
    const activity = makeActivity({ name: 'Morning run', activityType: 'run' })

    const previewed = withTrimPreview(activity, makeTrimPreview())

    expect(previewed.name).toBe('Morning run')
    expect(previewed.activityType).toBe('run')
  })
})
