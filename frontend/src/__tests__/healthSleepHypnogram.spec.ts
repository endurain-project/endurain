import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'

import type { User } from '@/features/auth/types'
import type { SleepStage } from '@/features/health/types'

import i18n from '@/i18n'
import HealthSleepHypnogram from '@/features/health/components/HealthSleepHypnogram.vue'

const currentUser = ref<Partial<User>>({})

vi.mock('@/features/auth/composables/useCurrentUser', () => ({
  useCurrentUser: () => ({ data: currentUser }),
}))

const stage = (startTimeGmt: string, endTimeGmt: string): SleepStage => ({
  stageType: 'deep',
  startTimeGmt,
  endTimeGmt,
  durationSeconds: null,
})

/** The first and last label of the time axis of a night, read in the zone it was slept in. */
function axisEnds(offsetMinutes = 0): string[] {
  const wrapper = mount(HealthSleepHypnogram, {
    props: { stages: [stage('2026-06-24T19:05:00Z', '2026-06-25T04:05:00Z')], offsetMinutes },
    global: { plugins: [i18n] },
  })
  const labels = wrapper
    .findAll('svg text')
    .map((label) => label.text().replace(/\s/g, ' '))
    .filter((label) => /\d/.test(label))
  return [labels[0]!, labels[labels.length - 1]!]
}

afterEach(() => {
  currentUser.value = {}
})

describe('HealthSleepHypnogram time axis', () => {
  it('stays on a 24-hour clock while the user follows the language', () => {
    expect(axisEnds(120)).toEqual(['21:05', '06:05'])
  })

  it('follows a chosen time format', () => {
    currentUser.value = { timeFormat: '12_hour' }
    expect(axisEnds(120)).toEqual(['9:05 PM', '6:05 AM'])

    currentUser.value = { timeFormat: '24_hour' }
    expect(axisEnds()).toEqual(['19:05', '04:05'])
  })
})
