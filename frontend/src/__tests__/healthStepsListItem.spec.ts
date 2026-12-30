import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

import { mount } from '@vue/test-utils'

import type { StepsEntry } from '@/features/health/types'

import i18n from '@/i18n'
import HealthStepsListItem from '@/features/health/components/HealthStepsListItem.vue'

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: ref(null) }),
}))

const LABELS: Record<string, string> = {
  manual: 'Entered in Endurain',
  garmin: 'Garmin Connect',
  client: 'My watch',
}

function record(source: StepsEntry['source'], steps: number): StepsEntry {
  return {
    id: `record-${source}`,
    userId: '00000000-0000-4000-8000-000000000001',
    version: 2,
    dataSourceId: source,
    date: '2026-10-30',
    steps,
    source,
  }
}

function mountDay(...records: StepsEntry[]) {
  return mount(HealthStepsListItem, {
    props: { day: { date: '2026-10-30', records }, labelOf: (id: string) => LABELS[id] ?? '' },
    global: { plugins: [i18n] },
  })
}

const EDIT = '[aria-label="Edit entry"]'
const DELETE = '[aria-label="Delete entry"]'
const TOGGLE = '[aria-expanded]'

describe('HealthStepsListItem', () => {
  it('shows a day the user entered without a source, and lets them change it', async () => {
    const entry = record('manual', 900)
    const wrapper = mountDay(entry)

    expect(wrapper.text()).toContain('900')
    expect(wrapper.text()).toContain('Oct 30, 2026')
    expect(wrapper.text()).not.toContain('Entered in Endurain')
    expect(wrapper.find(TOGGLE).exists()).toBe(false)
    await wrapper.get(EDIT).trigger('click')
    await wrapper.get(DELETE).trigger('click')
    expect(wrapper.emitted('edit')).toEqual([[entry]])
    expect(wrapper.emitted('delete')).toEqual([[entry]])
  })

  it.each([
    ['garmin', 'Garmin Connect', 1],
    ['client', 'My watch', 0],
  ] as const)('names a %s source and only lets the record be deleted', (kind, label, logos) => {
    const wrapper = mountDay(record(kind, 900))

    expect(wrapper.text()).toContain(label)
    expect(wrapper.findAll('img')).toHaveLength(logos)
    expect(wrapper.find(EDIT).exists()).toBe(false)
    expect(wrapper.find(DELETE).exists()).toBe(true)
  })

  it('shows the used record and expands to one line per source', async () => {
    const garmin = record('garmin', 700)
    const manual = record('manual', 900)
    const wrapper = mountDay(garmin, manual)

    expect(wrapper.get('.text-item-title').text()).toBe('700')
    expect(wrapper.text()).not.toContain('900')
    expect(wrapper.get(TOGGLE).text()).toBe('2 sources')
    expect(wrapper.get(TOGGLE).attributes('aria-expanded')).toBe('false')

    await wrapper.get(TOGGLE).trigger('click')
    expect(wrapper.get(TOGGLE).attributes('aria-expanded')).toBe('true')
    const lines = wrapper.findAll('li')
    expect(lines.map((line) => line.text())).toEqual([
      expect.stringMatching(/700\s*Garmin Connect/),
      expect.stringMatching(/900\s*Entered in Endurain/),
    ])
    expect(lines.map((line) => line.find(EDIT).exists())).toEqual([false, true])

    await lines[1]!.get(EDIT).trigger('click')
    await lines[0]!.get(DELETE).trigger('click')
    expect(wrapper.emitted('edit')).toEqual([[manual]])
    expect(wrapper.emitted('delete')).toEqual([[garmin]])
  })
})
