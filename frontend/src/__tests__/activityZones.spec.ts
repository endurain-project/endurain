import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import type { ZoneBucket } from '@/features/activities/types'

import ActivityZones from '@/features/activities/components/ActivityZones.vue'
import { formatPaceRange, formatWholeRange } from '@/features/activities/utils/zones'
import i18n from '@/i18n'

/** Builds a zone bucket; unset fields default to an empty zone. */
function bucket(zone: number, low: number | null, high: number | null, extra = {}): ZoneBucket {
  return { zone, percent: 0, low, high, timeSeconds: 0, ...extra }
}

/** Five heart-rate zones for a max of 170 bpm: edges 102, 119, 136 and 153. */
const HR_ZONES: ZoneBucket[] = [
  bucket(1, null, 102, { percent: 10, timeSeconds: 600 }),
  bucket(2, 102, 119, { percent: 20, timeSeconds: 1200 }),
  bucket(3, 119, 136, { percent: 30 }),
  bucket(4, 136, 153, { percent: 25 }),
  bucket(5, 153, null, { percent: 15 }),
]

describe('formatWholeRange', () => {
  it('labels the zones of a 170 bpm max', () => {
    expect(HR_ZONES.map(formatWholeRange)).toEqual([
      '< 102',
      '102 - 118',
      '119 - 135',
      '136 - 152',
      '≥ 153',
    ])
  })

  it('rounds fractional edges up, the way the samples are binned', () => {
    expect(formatWholeRange(bucket(2, 101.5, 118.2))).toBe('102 - 118')
    expect(formatWholeRange(bucket(1, null, 101.5))).toBe('< 102')
    expect(formatWholeRange(bucket(6, 150.2, null))).toBe('≥ 151')
  })

  it('gives no label to a zone without bounds', () => {
    expect(formatWholeRange(bucket(2, null, null))).toBe('')
  })

  it('gives one value to a zone holding one whole number and no label to one holding none', () => {
    expect(formatWholeRange(bucket(2, 112.5, 114))).toBe('113')
    expect(formatWholeRange(bucket(2, 113.1, 114))).toBe('')
  })
})

describe('formatPaceRange', () => {
  // Bounds are speeds in m/s, ascending: zone 1 is the slowest.
  const zones = [bucket(1, null, 2.5), bucket(2, 2.5, 3), bucket(3, 3, 4), bucket(4, 4, null)]

  it('orders the bounds slow to fast, zone 1 being the slowest', () => {
    expect(zones.map((zone) => formatPaceRange(zone, 'run', 'metric'))).toEqual([
      '> 6:40',
      '6:40 - 5:33',
      '5:33 - 4:10',
      '≤ 4:10',
    ])
  })

  it('formats the bounds in the user units', () => {
    expect(formatPaceRange(zones[1]!, 'run', 'imperial')).toBe('10:44 - 8:56')
  })

  it('gives no label to a zone without bounds', () => {
    expect(formatPaceRange(bucket(2, null, null), 'run', 'metric')).toBe('')
  })
})

describe('ActivityZones', () => {
  function mountZones(zones: ZoneBucket[]) {
    return mount(ActivityZones, {
      props: { zones, formatRange: formatWholeRange },
      global: { plugins: [i18n] },
    })
  }

  it('renders one bar per zone with its label, range, share and time', () => {
    const wrapper = mountZones(HR_ZONES)

    const bars = wrapper.findAll('[role="progressbar"]')
    expect(bars).toHaveLength(5)
    expect(bars.map((bar) => bar.attributes('aria-valuenow'))).toEqual([
      '10',
      '20',
      '30',
      '25',
      '15',
    ])
    const zone = i18n.global.t('activities.zones.zone')
    expect(wrapper.text()).toContain(`${zone} 1`)
    expect(wrapper.text()).toContain('< 102')
    expect(wrapper.text()).toContain('102 - 118')
    expect(wrapper.text()).toContain('≥ 153')
    expect(wrapper.text()).toContain('10:00')
  })

  it('draws as many bars as there are zones', () => {
    const zones = Array.from({ length: 7 }, (_, index) => bucket(index + 1, null, null))
    expect(mountZones(zones).findAll('[role="progressbar"]')).toHaveLength(7)
  })

  it('calls formatRange with each zone', () => {
    const seen: number[] = []
    const wrapper = mount(ActivityZones, {
      props: {
        zones: HR_ZONES,
        formatRange: (zone: ZoneBucket) => {
          seen.push(zone.zone)
          return `r${zone.zone}`
        },
      },
      global: { plugins: [i18n] },
    })
    expect(seen).toEqual([1, 2, 3, 4, 5])
    expect(wrapper.text()).toContain('r3')
  })

  it('renders nothing for an empty list', () => {
    expect(mountZones([]).findAll('[role="progressbar"]')).toHaveLength(0)
  })

  it('shows the share and time but no range for a viewer other than the owner, who gets no bounds', () => {
    const wrapper = mountZones(HR_ZONES.map((zone) => ({ ...zone, low: null, high: null })))

    expect(wrapper.findAll('.text-caption').map((caption) => caption.text())).not.toContain('')
    expect(wrapper.text()).not.toMatch(/[<≥]|\d+ - \d+/)
    expect(wrapper.findAll('[role="progressbar"]')).toHaveLength(5)
    expect(wrapper.text()).toContain('10:00')
  })

  it('hides the time of a zone without any', () => {
    const wrapper = mountZones([bucket(1, null, 102, { percent: 0 })])
    expect(wrapper.text()).not.toMatch(/\d+:\d\d/)
  })
})
