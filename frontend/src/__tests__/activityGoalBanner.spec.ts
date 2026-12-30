import { describe, expect, it } from 'vitest'

import { mount } from '@vue/test-utils'

import type { CompletedGoal } from '@/features/activities/types'

import ActivityGoalBanner from '@/features/goals/components/ActivityGoalBanner.vue'
import i18n from '@/i18n'

const WEEKLY_RUN: CompletedGoal = { interval: 'weekly', activityType: 'run', metric: 'distance' }

function mountBanner(goals: CompletedGoal[]) {
  return mount(ActivityGoalBanner, { props: { goals }, global: { plugins: [i18n] } })
}

const textOf = (wrapper: ReturnType<typeof mountBanner>) => wrapper.text().replace(/\s+/g, ' ')

describe('ActivityGoalBanner', () => {
  it('names the goal the activity completed', () => {
    expect(textOf(mountBanner([WEEKLY_RUN]))).toBe('Goal completeRun · Weekly · Distance')
  })

  it.each([
    [1, '+1 more goal'],
    [2, '+2 more goals'],
  ])('shows the first goal and counts %i more', (others, label) => {
    const wrapper = mountBanner([
      { ...WEEKLY_RUN, interval: 'yearly' },
      ...Array.from({ length: others }, () => WEEKLY_RUN),
    ])

    expect(textOf(wrapper)).toBe(`Goal completeRun · Yearly · Distance${label}`)
  })

  it('shows nothing without a goal', () => {
    expect(mountBanner([]).find('[data-testid="activity-goal-banner"]').exists()).toBe(false)
  })
})
