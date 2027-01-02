import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import type { ActivityStreams } from '@/features/activities/types'

import i18n from '@/i18n'
import ActivityTrimCard from '@/features/activities/components/ActivityTrimCard.vue'

import { makeActivity } from './fixtures/activity'

/** A 50 s series sampled every 10 s, its distance counting 80 m per step. */
const STREAMS: ActivityStreams = {
  offsetsMs: [0, 10_000, 20_000, 30_000, 40_000, 50_000],
  latitude: null,
  longitude: null,
  elevation: null,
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
}

/**
 * Mounts the strip over a series.
 *
 * @param overrides - Activity fields to override; the default keeps every sample.
 * @returns The mounted card.
 */
function mountCard(overrides: Parameters<typeof makeActivity>[0] = {}) {
  return mount(ActivityTrimCard, {
    props: {
      activity: makeActivity(overrides),
      streams: STREAMS,
      units: 'metric',
      pending: false,
    },
    global: { plugins: [i18n] },
  })
}

/**
 * One handle of the strip, which the template renders start then end.
 *
 * @param wrapper - The mounted card.
 * @param edge - Which end of the kept stretch to reach for.
 * @returns The handle.
 */
function handle(wrapper: ReturnType<typeof mountCard>, edge: 'start' | 'end') {
  const found = wrapper.findAll('[role="slider"]')[edge === 'start' ? 0 : 1]
  if (!found) {
    throw new Error(`the strip offers no ${edge} handle`)
  }
  return found
}

describe('the trim strip', () => {
  it('names the whole recording it offers and keeps the trim button parked', () => {
    const wrapper = mountCard()

    expect(wrapper.text()).toContain('00:50')
    expect(wrapper.find('[data-testid="trim-apply"]').attributes('disabled')).toBeDefined()
  })

  it('moves a handle by the keyboard and then asks for that stretch from the recording start', async () => {
    const wrapper = mountCard()
    await handle(wrapper, 'start').trigger('keydown', { key: 'ArrowRight' })
    await wrapper.find('[data-testid="trim-apply"]').trigger('click')

    // One step is a hundredth of the 50 s recording, so 1 s; the recording is untrimmed, so the
    // offset on the served series is the recording's own.
    expect(wrapper.emitted('trim')?.[0]).toEqual([{ startMs: 1000, endMs: 50_000 }])
  })

  it('asks for a stretch measured from the recording start when the activity is already trimmed', async () => {
    const wrapper = mountCard({ trimStartMs: 20_000, trimEndMs: 50_000 })
    await handle(wrapper, 'end').trigger('keydown', { key: 'ArrowLeft' })
    await wrapper.find('[data-testid="trim-apply"]').trigger('click')

    // The series shown starts at the recording's 20 s and its stored window ends at its own 30 s,
    // so one step off that end is the recording's 49 s.
    expect(wrapper.emitted('trim')?.[0]).toEqual([{ startMs: 20_000, endMs: 49_000 }])
  })

  it('offers to hand back the whole recording only when one is cut short', async () => {
    const trimmed = mountCard({ trimStartMs: 20_000, trimEndMs: 50_000 })
    await trimmed.find('[data-testid="trim-clear"]').trigger('click')
    const whole = mountCard()

    expect(trimmed.emitted('clear')).toHaveLength(1)
    expect(whole.find('[data-testid="trim-clear"]').exists()).toBe(false)
  })

  it('carries a close button that asks to put the strip away', async () => {
    const wrapper = mountCard()

    const close = wrapper.get('[data-testid="trim-close"]')
    expect(close.text()).toBe(i18n.global.t('activities.trim.close'))
    await close.trigger('click')

    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('parks the close button while a trim is in flight', () => {
    const wrapper = mount(ActivityTrimCard, {
      props: { activity: makeActivity(), streams: STREAMS, units: 'metric', pending: true },
      global: { plugins: [i18n] },
    })

    expect(wrapper.get('[data-testid="trim-close"]').attributes('disabled')).toBeDefined()
  })

  it('offers nothing for a recording with no stretch to choose', () => {
    const wrapper = mount(ActivityTrimCard, {
      props: {
        activity: makeActivity(),
        streams: { ...STREAMS, offsetsMs: [0], distance: [0], heartRate: [140] },
        units: 'metric',
        pending: false,
      },
      global: { plugins: [i18n] },
    })

    expect(wrapper.exists()).toBe(true)
    expect(wrapper.find('[data-testid="trim-track"]').exists()).toBe(false)
  })
})
