import type { ActivityWorkoutSet, ActivityWorkoutStep } from '@/features/activities/types'

/**
 * Expands `repeat_until_steps_cmplt` directives into concrete steps by repeating
 * the two preceding steps `targetValue - 1` times. Pure, so it is unit-testable.
 *
 * @param steps - The raw workout steps, in order.
 * @returns The expanded list of steps.
 */
export function expandWorkoutSteps(steps: ActivityWorkoutStep[]): ActivityWorkoutStep[] {
  const result: ActivityWorkoutStep[] = []
  steps.forEach((step, index) => {
    if (step.durationType === 'repeat_until_steps_cmplt') {
      const repeatCount = step.targetValue ?? 0
      const stepsToRepeat = steps.slice(Math.max(index - 2, 0), index)
      for (let i = 1; i < repeatCount; i += 1) {
        result.push(...stepsToRepeat)
      }
    } else {
      result.push(step)
    }
  })
  return result
}

/** The FIT profile category key meaning "no category" (code 65534). */
const UNKNOWN_CATEGORY_KEY = 'unknown'

/**
 * Turns a canonical FIT profile key into display text: underscores become spaces and the first
 * letter is upper-cased (`barbell_bench_press` -> `Barbell bench press`).
 *
 * @param key - The canonical profile key.
 * @returns The humanised label.
 */
export function humanizeKey(key: string): string {
  const spaced = key.replace(/_/g, ' ')
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

/**
 * Looks up the translated label of an exercise category key.
 *
 * @param key - The canonical category key.
 * @returns The translation, or `null` when the locale has none for the key.
 */
export type CategoryLabelLookup = (key: string) => string | null

function categoryLabel(key: string | null, lookup: CategoryLabelLookup): string | null {
  if (key === null || key === UNKNOWN_CATEGORY_KEY) {
    return null
  }
  return lookup(key) ?? humanizeKey(key)
}

function keyLabel(
  exerciseKey: string | null,
  categoryKey: string | null,
  lookup: CategoryLabelLookup,
): string | null {
  if (exerciseKey !== null) {
    return humanizeKey(exerciseKey)
  }
  return categoryLabel(categoryKey, lookup)
}

/**
 * A step's own name; an empty or whitespace-only name counts as none.
 *
 * @param step - The workout step.
 * @returns The name, or `null` when the step has none.
 */
function ownName(step: ActivityWorkoutStep): string | null {
  return step.name?.trim() ? step.name : null
}

/**
 * The label of a workout step: its own name, else the exercise from its profile key, else the
 * translated category. Pure; the name is user text, so render it as text only.
 *
 * @param step - The workout step.
 * @param lookup - Resolves a category key to its translation.
 * @returns The label, or `null` when the step names nothing.
 */
export function workoutStepLabel(
  step: ActivityWorkoutStep,
  lookup: CategoryLabelLookup,
): string | null {
  return ownName(step) ?? keyLabel(step.exerciseNameKey, step.exerciseCategoryKey, lookup)
}

/**
 * The label of a performed set: the name of the activity's first step with the same
 * category/exercise code pair, else the label from the set's own keys.
 *
 * @param set - The performed set.
 * @param steps - The activity's own workout steps.
 * @param lookup - Resolves a category key to its translation.
 * @returns The label, or `null` when nothing names the set.
 */
export function workoutSetLabel(
  set: ActivityWorkoutSet,
  steps: ActivityWorkoutStep[],
  lookup: CategoryLabelLookup,
): string | null {
  if (set.category !== null && set.categorySubtype !== null) {
    const step = steps.find(
      (candidate) =>
        candidate.exerciseCategory === set.category &&
        candidate.exerciseName === set.categorySubtype,
    )
    const name = step ? ownName(step) : null
    if (name !== null) {
      return name
    }
  }
  return keyLabel(set.categorySubtypeKey, set.categoryKey, lookup)
}
