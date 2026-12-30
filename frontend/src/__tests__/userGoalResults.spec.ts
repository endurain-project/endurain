import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'

import type { GoalProgress } from '@/features/goals/types'

import i18n from '@/i18n'
import UserGoalResults from '@/features/home/components/UserGoalResults.vue'

const goal: GoalProgress = {
  goalId: 'g1',
  interval: 'weekly',
  activityType: 'run',
  goalType: 'distance',
  total: 24000,
  target: 30000,
  percentageCompleted: 80,
}

describe('UserGoalResults', () => {
  it('puts a space between the target and its unit', () => {
    const wrapper = mount(UserGoalResults, {
      props: { goals: [goal], units: 'metric' },
      global: { plugins: [i18n] },
    })

    expect(wrapper.text()).toContain('24.00 / 30.00 km')
  })
})
