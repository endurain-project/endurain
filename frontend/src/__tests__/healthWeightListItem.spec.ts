import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { mount } from '@vue/test-utils'

import type { WeightEntry } from '@/features/health/types'

import i18n from '@/i18n'
import HealthRestingHeartRateListItem from '@/features/health/components/HealthRestingHeartRateListItem.vue'
import HealthWeightListItem from '@/features/health/components/HealthWeightListItem.vue'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

const LABELS: Record<string, string> = { manual: 'Entered in Endurain', garmin: 'Garmin Connect' }
const labelOf = (id: string) => LABELS[id] ?? ''

function record(
  source: WeightEntry['source'],
  weightKg: number,
  bodyFatPct: number | null,
): WeightEntry {
  return {
    id: `record-${source}`,
    userId: '00000000-0000-4000-8000-000000000001',
    version: 2,
    dataSourceId: source,
    source,
    date: '2026-10-30',
    weightKg,
    bmi: null,
    bodyFatPct,
    bodyWaterPct: null,
    boneMassKg: null,
    muscleMassKg: null,
  }
}

const DETAILS = '[aria-label="Toggle body composition details"]'

describe('HealthWeightListItem', () => {
  it('reveals the body composition of a day with one source', async () => {
    const wrapper = mount(HealthWeightListItem, {
      props: {
        day: { date: '2026-10-30', records: [record('garmin', 72, 18)] },
        labelOf,
        weightUnits: 'metric',
      },
      global: { plugins: [i18n] },
    })

    expect(wrapper.text()).toContain('Garmin Connect')
    expect(wrapper.find('dl').exists()).toBe(false)
    await wrapper.get(DETAILS).trigger('click')
    expect(wrapper.get('dl').text()).toContain('18')
  })

  it('offers the details of each source that has any', async () => {
    const wrapper = mount(HealthWeightListItem, {
      props: {
        day: {
          date: '2026-10-30',
          records: [record('manual', 71, null), record('garmin', 72, 18)],
        },
        labelOf,
        weightUnits: 'metric',
      },
      global: { plugins: [i18n] },
    })
    expect(wrapper.find(DETAILS).exists()).toBe(false)

    await wrapper.get('[aria-expanded]').trigger('click')

    const lines = wrapper.findAll('li')
    expect(lines.map((line) => line.find(DETAILS).exists())).toEqual([false, true])
    await lines[1]!.get(DETAILS).trigger('click')
    expect(lines[1]!.get('dl').text()).toContain('18')
  })
})

describe('HealthRestingHeartRateListItem', () => {
  it.each([
    ['garmin', true],
    ['manual', false],
  ] as const)('names the source of a %s night: %s', (source, named) => {
    const wrapper = mount(HealthRestingHeartRateListItem, {
      props: {
        entry: {
          id: 'night',
          dataSourceId: source,
          source,
          date: '2026-10-30',
          restingHeartRate: 52,
        },
        labelOf,
      },
      global: { plugins: [i18n] },
    })

    expect(wrapper.text()).toContain('52')
    expect(wrapper.text().includes(LABELS[source]!)).toBe(named)
  })
})
