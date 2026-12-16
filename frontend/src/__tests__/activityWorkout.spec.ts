import { mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  ActivitySetDto,
  ActivityWorkoutSet,
  ActivityWorkoutStep,
  ActivityWorkoutStepDto,
} from '@/features/activities/types'

import ActivityWorkoutSets from '@/features/activities/components/ActivityWorkoutSets.vue'
import i18n from '@/i18n'
import { apiFetch } from '@/services/http'
import {
  fetchActivitySets,
  fetchActivityWorkoutSteps,
  mapActivitySet,
  mapActivityWorkoutStep,
} from '@/features/activities/services/activities'
import {
  expandWorkoutSteps,
  humanizeKey,
  workoutSetLabel,
  workoutStepLabel,
} from '@/features/activities/utils/workout'
import { activityUuid } from './fixtures/activity'

vi.mock('@/services/http', () => ({ apiFetch: vi.fn<typeof apiFetch>() }))

beforeEach(() => {
  vi.mocked(apiFetch).mockReset()
})

function makeStep(overrides: Partial<ActivityWorkoutStep> = {}): ActivityWorkoutStep {
  return {
    durationType: 'time',
    durationValue: 60,
    exerciseCategory: null,
    exerciseCategoryKey: null,
    exerciseName: null,
    exerciseNameKey: null,
    exerciseWeight: null,
    intensity: 'active',
    messageIndex: 0,
    name: null,
    secondaryTargetValue: null,
    targetType: null,
    targetValue: null,
    ...overrides,
  }
}

describe('expandWorkoutSteps', () => {
  it('passes non-repeat steps through unchanged', () => {
    const steps = [makeStep({ messageIndex: 0 }), makeStep({ messageIndex: 1 })]
    expect(expandWorkoutSteps(steps).map((step) => step.messageIndex)).toEqual([0, 1])
  })

  it('expands a repeat directive by repeating the prior two steps', () => {
    const steps = [
      makeStep({ messageIndex: 0 }),
      makeStep({ messageIndex: 1 }),
      makeStep({ messageIndex: 2, durationType: 'repeat_until_steps_cmplt', targetValue: 3 }),
    ]
    // Original A,B then the repeat block adds A,B twice (count 3 - 1 = 2).
    expect(expandWorkoutSteps(steps).map((step) => step.messageIndex)).toEqual([0, 1, 0, 1, 0, 1])
  })
})

function makeSet(overrides: Partial<ActivityWorkoutSet> = {}): ActivityWorkoutSet {
  return {
    id: activityUuid(9),
    category: null,
    categoryKey: null,
    categorySubtype: null,
    categorySubtypeKey: null,
    duration: 60,
    repetitions: 10,
    setType: 'active',
    weight: null,
    ...overrides,
  }
}

const categories: Record<string, string> = { bench_press: 'Supino' }
const lookup = (key: string): string | null => categories[key] ?? null

describe('humanizeKey', () => {
  it('turns underscores into spaces and upper-cases the first letter only', () => {
    expect(humanizeKey('barbell_bench_press')).toBe('Barbell bench press')
    expect(humanizeKey('3_way_calf_raise')).toBe('3 way calf raise')
  })
})

describe('workoutStepLabel', () => {
  it('prefers the step own name', () => {
    const step = makeStep({
      name: 'My press',
      exerciseNameKey: 'barbell_bench_press',
      exerciseCategoryKey: 'bench_press',
    })
    expect(workoutStepLabel(step, lookup)).toBe('My press')
  })

  it('falls back to the humanised exercise key', () => {
    const step = makeStep({
      exerciseNameKey: 'barbell_bench_press',
      exerciseCategoryKey: 'bench_press',
    })
    expect(workoutStepLabel(step, lookup)).toBe('Barbell bench press')
  })

  it('falls back to the translated category', () => {
    expect(workoutStepLabel(makeStep({ exerciseCategoryKey: 'bench_press' }), lookup)).toBe(
      'Supino',
    )
  })

  it('humanises a category the locale has no translation for', () => {
    expect(workoutStepLabel(makeStep({ exerciseCategoryKey: 'future_move' }), lookup)).toBe(
      'Future move',
    )
  })

  it.each(['', '   '])('treats the blank name %j as absent', (name) => {
    const step = makeStep({ name, exerciseNameKey: 'barbell_bench_press' })
    expect(workoutStepLabel(step, lookup)).toBe('Barbell bench press')
    expect(workoutStepLabel(makeStep({ name }), lookup)).toBeNull()
  })

  it('treats the unknown category and a missing key as nothing', () => {
    expect(workoutStepLabel(makeStep({ exerciseCategoryKey: 'unknown' }), lookup)).toBeNull()
    expect(workoutStepLabel(makeStep(), lookup)).toBeNull()
  })
})

describe('workoutSetLabel', () => {
  const named = makeStep({ exerciseCategory: 1, exerciseName: 5, name: 'Heavy bench' })

  it('takes the name of the first step with the same code pair', () => {
    const other = makeStep({ exerciseCategory: 1, exerciseName: 5, name: 'Second' })
    const set = makeSet({
      category: 1,
      categorySubtype: 5,
      categorySubtypeKey: 'barbell_bench_press',
    })
    expect(workoutSetLabel(set, [named, other], lookup)).toBe('Heavy bench')
  })

  it('ignores steps with another code pair and uses the set keys', () => {
    const set = makeSet({
      category: 1,
      categorySubtype: 6,
      categorySubtypeKey: 'barbell_bench_press',
      categoryKey: 'bench_press',
    })
    expect(workoutSetLabel(set, [named], lookup)).toBe('Barbell bench press')
  })

  it('falls back to the translated category, then to nothing', () => {
    expect(workoutSetLabel(makeSet({ categoryKey: 'bench_press' }), [], lookup)).toBe('Supino')
    expect(workoutSetLabel(makeSet({ categoryKey: 'unknown' }), [], lookup)).toBeNull()
  })

  it.each(['', '   '])('treats the blank step name %j as absent', (name) => {
    const step = makeStep({ exerciseCategory: 1, exerciseName: 5, name })
    const set = makeSet({
      category: 1,
      categorySubtype: 5,
      categorySubtypeKey: 'barbell_bench_press',
    })
    expect(workoutSetLabel(set, [step], lookup)).toBe('Barbell bench press')
  })

  it('does not match a set without codes to a step without codes', () => {
    const step = makeStep({ name: 'Nameless pair' })
    expect(workoutSetLabel(makeSet(), [step], lookup)).toBeNull()
  })
})

describe('workout mappers', () => {
  it('maps a workout step', () => {
    const dto: ActivityWorkoutStepDto = {
      activity_id: activityUuid(5),
      duration_type: 'reps',
      duration_value: 12,
      exercise_category: 1,
      exercise_category_key: 'bench_press',
      exercise_name: 5,
      exercise_name_key: 'barbell_bench_press',
      exercise_weight: 40,
      id: activityUuid(7),
      intensity: 'active',
      message_index: 0,
      name: 'My press',
      notes: null,
      secondary_target_value: null,
      target_type: null,
      target_value: null,
      weight_display_unit: 'kg',
    }
    expect(mapActivityWorkoutStep(dto)).toEqual({
      durationType: 'reps',
      durationValue: 12,
      exerciseCategory: 1,
      exerciseCategoryKey: 'bench_press',
      exerciseName: 5,
      exerciseNameKey: 'barbell_bench_press',
      exerciseWeight: 40,
      intensity: 'active',
      messageIndex: 0,
      name: 'My press',
      secondaryTargetValue: null,
      targetType: null,
      targetValue: null,
    })
  })

  it('maps a workout step whose file named no duration type to a null duration type', () => {
    const dto: ActivityWorkoutStepDto = {
      activity_id: activityUuid(5),
      id: activityUuid(7),
      message_index: 1,
    }
    expect(mapActivityWorkoutStep(dto).durationType).toBeNull()
  })

  it('maps a workout set', () => {
    const dto: ActivitySetDto = {
      activity_id: activityUuid(5),
      category: 1,
      category_key: 'bench_press',
      category_subtype: 5,
      category_subtype_key: 'barbell_bench_press',
      duration: 60,
      id: activityUuid(9),
      repetitions: 12,
      set_type: 'active',
      start_time: '2024-01-01T00:00:00Z',
      weight: 40,
    }
    expect(mapActivitySet(dto)).toEqual({
      id: activityUuid(9),
      category: 1,
      categoryKey: 'bench_press',
      categorySubtype: 5,
      categorySubtypeKey: 'barbell_bench_press',
      duration: 60,
      repetitions: 12,
      setType: 'active',
      weight: 40,
    })
  })
})

describe('workout fetchers', () => {
  it('fetches workout steps from the authenticated endpoint', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce({ items: [], next: null })
    await fetchActivityWorkoutSteps(activityUuid(5), { authenticated: true })
    expect(apiFetch).toHaveBeenCalledWith(
      `/activities/${activityUuid(5)}/workout-steps?num_records=200&page_number=1`,
      {
        auth: true,
        signal: undefined,
      },
    )
  })

  it('fetches workout sets from the public endpoint when anonymous', async () => {
    vi.mocked(apiFetch).mockResolvedValueOnce(null)
    const sets = await fetchActivitySets(activityUuid(5), { authenticated: false })
    expect(apiFetch).toHaveBeenCalledWith(
      `/public/activities/${activityUuid(5)}/sets?num_records=200&page_number=1`,
      {
        auth: false,
        signal: undefined,
      },
    )
    expect(sets).toEqual([])
  })
})

describe('ActivityWorkoutSets', () => {
  it('names no exercise for a rest step', () => {
    const wrapper = mount(ActivityWorkoutSets, {
      props: {
        workoutSteps: [
          makeStep({ messageIndex: 0, name: 'Squat' }),
          makeStep({ messageIndex: 1, intensity: 'rest' }),
        ],
        workoutSets: [],
      },
      global: { plugins: [i18n] },
    })

    const rest = wrapper.findAll('tbody tr')[1]!
    expect(rest.text()).toContain('--')
    expect(rest.text()).not.toContain('Exercise')
  })
})
